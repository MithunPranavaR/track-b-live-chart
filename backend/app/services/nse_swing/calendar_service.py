"""NSE Exchange Trading Calendar abstraction (Asia/Kolkata).

Supports official exchange holidays, special sessions (e.g., Muhurat Trading),
and trading-session arithmetic without assuming every weekday is a trading day.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
CALENDAR_VERSION = "nse_eq_calendar_2024_2026_v1"
CALENDAR_SOURCE = "nse_official_holiday_circulars"

REGULAR_OPEN_IST = time(9, 15)
REGULAR_CLOSE_IST = time(15, 30)
ORB_15M_CLOSE_IST = time(9, 30)
DEFAULT_ENTRY_CUTOFF_IST = time(14, 30)


def normalize_session_datetime(
    value: datetime | date | str,
    *,
    naive_tz: ZoneInfo | timezone = IST,
) -> datetime:
    """Normalize date, naive datetime, UTC-aware datetime, or IST-aware datetime into IST datetime.

    Never invokes ``astimezone()`` directly on a ``datetime.date`` object.
    """
    if isinstance(value, str):
        raw = value.strip()
        if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
            value = date.fromisoformat(raw)
        else:
            value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=naive_tz).astimezone(IST)
        return value.astimezone(IST)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=IST)
    raise TypeError(f"Unsupported session date/datetime type: {type(value).__name__}")


def normalize_to_utc(
    value: datetime | date | str,
    *,
    naive_tz: ZoneInfo | timezone = timezone.utc,
) -> datetime:
    """Normalize date, naive datetime, or aware datetime into a UTC-aware datetime."""
    if isinstance(value, str):
        raw = value.strip()
        if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
            value = date.fromisoformat(raw)
        else:
            value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=naive_tz).astimezone(timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, date):
        return datetime.combine(value, time.min, tzinfo=IST).astimezone(timezone.utc)
    raise TypeError(f"Unsupported UTC date/datetime type: {type(value).__name__}")


def normalize_session_date(value: datetime | date | str) -> date:
    """Extract the canonical IST trading calendar date from any date/datetime/ISO input."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return normalize_session_datetime(value).date()

# Official NSE Capital Market holidays (2024–2026)
NSE_HOLIDAYS: frozenset[date] = frozenset({
    # 2024
    date(2024, 1, 22), date(2024, 1, 26), date(2024, 3, 8), date(2024, 3, 25),
    date(2024, 3, 29), date(2024, 4, 11), date(2024, 4, 17), date(2024, 5, 1),
    date(2024, 5, 20), date(2024, 6, 17), date(2024, 7, 17), date(2024, 8, 15),
    date(2024, 10, 2), date(2024, 11, 1), date(2024, 11, 15), date(2024, 11, 20),
    date(2024, 12, 25),
    # 2025
    date(2025, 2, 26), date(2025, 3, 14), date(2025, 3, 31), date(2025, 4, 10),
    date(2025, 4, 14), date(2025, 4, 18), date(2025, 5, 1), date(2025, 8, 15),
    date(2025, 8, 27), date(2025, 10, 2), date(2025, 10, 21), date(2025, 10, 22),
    date(2025, 11, 5), date(2025, 12, 25),
    # 2026
    date(2026, 1, 26), date(2026, 3, 3), date(2026, 3, 20), date(2026, 4, 3),
    date(2026, 4, 14), date(2026, 5, 1), date(2026, 8, 15), date(2026, 10, 2),
    date(2026, 10, 20), date(2026, 11, 10), date(2026, 11, 24), date(2026, 12, 25),
})

# Special sessions (weekends or festival Muhurat sessions explicitly open for trading)
NSE_SPECIAL_SESSIONS: dict[date, str] = {
    date(2024, 1, 20): "SPECIAL_SATURDAY_SESSION",
    date(2024, 3, 2): "SPECIAL_DR_SESSION",
    date(2024, 5, 18): "SPECIAL_DR_SESSION",
    date(2024, 11, 1): "MUHURAT_TRADING",
    date(2025, 2, 1): "UNION_BUDGET_SPECIAL_SESSION",
    date(2025, 10, 21): "MUHURAT_TRADING",
    date(2026, 2, 1): "UNION_BUDGET_SPECIAL_SESSION",
    date(2026, 11, 8): "MUHURAT_TRADING",
}


@dataclass(frozen=True)
class SessionInfo:
    trade_date: date
    is_trading_day: bool
    session_type: str  # REGULAR | SPECIAL_* | MUHURAT_TRADING | WEEKEND | HOLIDAY
    calendar_version: str = CALENDAR_VERSION
    calendar_source: str = CALENDAR_SOURCE


class NseTradingCalendar:
    """Exchange-calendar source with explicit holiday and special-session support."""

    def __init__(
        self,
        holidays: frozenset[date] = NSE_HOLIDAYS,
        special_sessions: dict[date, str] | None = None,
    ) -> None:
        self._holidays = holidays
        self._special_sessions = dict(NSE_SPECIAL_SESSIONS if special_sessions is None else special_sessions)

    @property
    def version(self) -> str:
        return CALENDAR_VERSION

    @property
    def source(self) -> str:
        return CALENDAR_SOURCE

    def get_session_info(self, d: date) -> SessionInfo:
        if d in self._special_sessions:
            return SessionInfo(trade_date=d, is_trading_day=True, session_type=self._special_sessions[d])
        if d.weekday() >= 5:
            return SessionInfo(trade_date=d, is_trading_day=False, session_type="WEEKEND")
        if d in self._holidays:
            return SessionInfo(trade_date=d, is_trading_day=False, session_type="HOLIDAY")
        return SessionInfo(trade_date=d, is_trading_day=True, session_type="REGULAR")

    def is_trading_day(self, d: date) -> bool:
        return self.get_session_info(d).is_trading_day

    def get_previous_trading_day(self, d: date) -> date:
        cur = d - timedelta(days=1)
        while not self.is_trading_day(cur):
            cur -= timedelta(days=1)
        return cur

    def get_latest_completed_trading_day(self, now_utc: datetime | date | None = None) -> date:
        if now_utc is None:
            now_ist = datetime.now(timezone.utc).astimezone(IST)
        elif isinstance(now_utc, datetime):
            now_ist = normalize_session_datetime(now_utc, naive_tz=timezone.utc)
        elif isinstance(now_utc, date):
            # A bare calendar date has no clock component; treat as session-close reference date
            return now_utc if self.is_trading_day(now_utc) else self.get_previous_trading_day(now_utc)
        else:
            now_ist = normalize_session_datetime(now_utc, naive_tz=timezone.utc)
        today = now_ist.date()
        if self.is_trading_day(today) and now_ist.time() >= time(15, 45):
            return today
        return self.get_previous_trading_day(today)

    def get_trading_days(self, start_date: date, end_date: date) -> list[date]:
        out: list[date] = []
        cur = start_date
        while cur <= end_date:
            if self.is_trading_day(cur):
                out.append(cur)
            cur += timedelta(days=1)
        return out

    def get_last_n_trading_days(self, end_date: date, n: int) -> list[date]:
        days: list[date] = []
        cur = end_date
        while len(days) < n:
            if self.is_trading_day(cur):
                days.append(cur)
            cur -= timedelta(days=1)
        days.reverse()
        return days

    def add_trading_sessions(self, start_date: date, n: int) -> date:
        cur = start_date
        step = 1 if n >= 0 else -1
        rem = abs(n)
        while rem > 0:
            cur += timedelta(days=step)
            if self.is_trading_day(cur):
                rem -= 1
        return cur


default_calendar = NseTradingCalendar()
