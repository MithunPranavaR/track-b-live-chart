"""Read-only Upstox historical candle adapter (API V3).

The instrument key is resolved at runtime from Upstox's official NSE BOD JSON
instrument master. This module intentionally has no order or trading methods.
"""
from __future__ import annotations

import asyncio
import calendar
import gzip
import json
import logging
import math
import re
import threading
import time as monotonic_time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from app.schemas.market import InstrumentOut, Interval
from app.providers.rate_limiter import RateLimitExceededError, UpstoxRateLimiter, default_rate_limiter
from app.services.observability import metrics

logger = logging.getLogger("market_lab.upstox")
IST = ZoneInfo("Asia/Kolkata")
INTERVAL_TO_MINUTES: dict[str, int] = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "1d": 375}
UPSTOX_INTRADAY_MIN_DATE = date(2022, 1, 1)
DEFAULT_STOCK_SYMBOLS = (
    "RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK", "ITC", "SBIN",
    "BHARTIARTL", "KOTAKBANK", "LT", "AXISBANK", "HINDUNILVR", "TATAMOTORS",
    "BAJFINANCE", "MARUTI", "SUNPHARMA", "TITAN", "ASIANPAINT", "TATASTEEL",
    "NTPC", "POWERGRID", "WIPRO", "HCLTECH", "ONGC", "COALINDIA", "ADANIENT",
    "ADANIPORTS", "ULTRACEMCO", "JSWSTEEL", "NESTLEIND", "TECHM", "M&M",
    "BAJAJFINSV", "INDUSINDBK", "HEROMOTOCO", "GRASIM", "EICHERMOT", "DIVISLAB",
    "CIPLA", "DRREDDY", "APOLLOHOSP", "TATACONSUM", "BRITANNIA", "BPCL",
    "SBILIFE", "HDFCLIFE", "LTIM", "SHRIRAMFIN", "HINDALCO", "BEL",
    "VEDL", "ZOMATO", "HAL", "JIOFIN", "TRENT", "VBL", "DLF", "CHOLAFIN",
    "SIEMENS", "PIDILITIND", "BANKBARODA", "PNB", "IOC", "GAIL", "AMBUJACEM",
    "ABB", "HAVELLS", "MOTHERSON", "DABUR", "SHREECEM", "INDIGO", "CANBK",
    "TVSMOTOR", "BOSCHLTD", "CUMMINSIND", "PERSISTENT", "POLYCAB", "COLPAL",
)


class UpstoxProviderError(Exception):
    """Safe, user-displayable provider failure that never includes credentials."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _normalized(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _master_payload(raw: bytes) -> list[dict[str, Any]]:
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    parsed = json.loads(raw.decode("utf-8-sig"))
    # Current BOD master is a JSON array. Accept a data envelope too, so a
    # harmless provider wrapper change fails gracefully rather than misparsing.
    if isinstance(parsed, dict):
        parsed = parsed.get("data", parsed.get("instruments"))
    if not isinstance(parsed, list) or not all(isinstance(item, dict) for item in parsed):
        raise ValueError("Unexpected Upstox instrument-master format")
    return parsed


def _is_nifty_50(item: dict[str, Any]) -> bool:
    if item.get("segment") != "NSE_INDEX" or item.get("instrument_type") != "INDEX":
        return False
    return _normalized(item.get("name")) == "NIFTY50" or _normalized(item.get("trading_symbol")) in {"NIFTY", "NIFTY50"}


def _is_sensex(item: dict[str, Any]) -> bool:
    if item.get("instrument_type") != "INDEX":
        return False
    norm = _normalized(item.get("trading_symbol"))
    norm_name = _normalized(item.get("name"))
    return norm == "SENSEX" or norm_name == "BSESENSEX" or norm_name == "SENSEX"


def _is_bankex(item: dict[str, Any]) -> bool:
    if item.get("instrument_type") != "INDEX":
        return False
    norm = _normalized(item.get("trading_symbol"))
    norm_name = _normalized(item.get("name"))
    return norm == "BANKEX" or norm_name == "BSEBANKEX" or norm_name == "BANKEX"


GLOBAL_INDICES: list[InstrumentOut] = [
    InstrumentOut(
        instrument_key="GLOBAL_INDEX|DJI",
        symbol="DOW JONES",
        name="Dow Jones Industrial Average",
        exchange="US",
        segment="INDEX",
        demo_only=False,
        has_meaningful_volume=False,
        volume_label=None,
    ),
    InstrumentOut(
        instrument_key="GLOBAL_INDEX|SP500",
        symbol="S&P 500",
        name="S&P 500 Index",
        exchange="US",
        segment="INDEX",
        demo_only=False,
        has_meaningful_volume=False,
        volume_label=None,
    ),
    InstrumentOut(
        instrument_key="GLOBAL_INDEX|NASDAQ",
        symbol="NASDAQ 100",
        name="Nasdaq 100 Index",
        exchange="US",
        segment="INDEX",
        demo_only=False,
        has_meaningful_volume=False,
        volume_label=None,
    ),
]


def _map_instrument(item: dict[str, Any]) -> InstrumentOut | None:
    segment = item.get("segment")
    instrument_type = item.get("instrument_type")
    key = item.get("instrument_key")
    exchange = item.get("exchange")
    if not isinstance(key, str) or not key or exchange not in ("NSE", "BSE"):
        return None
    if segment in ("NSE_INDEX", "BSE_INDEX") and instrument_type == "INDEX":
        name = str(item.get("name") or item.get("trading_symbol") or key)
        if _is_nifty_50(item):
            symbol = "NIFTY 50"
        elif _is_sensex(item):
            symbol = "SENSEX"
        elif _is_bankex(item):
            symbol = "BANKEX"
        elif _normalized(item.get("trading_symbol")) == "SENSEX50":
            symbol = "SENSEX 50"
        elif _normalized(item.get("trading_symbol")) == "BSE500":
            symbol = "BSE 500"
        else:
            symbol = str(item.get("trading_symbol") or name)
        return InstrumentOut(
            instrument_key=key,
            symbol=symbol,
            name=name,
            exchange=str(exchange or ("BSE" if segment == "BSE_INDEX" else "NSE")),
            segment="INDEX",
            demo_only=False,
            has_meaningful_volume=False,
            volume_label=None,
        )
    if segment == "NSE_EQ" and instrument_type == "EQ":
        symbol = str(item.get("trading_symbol") or "")
        if symbol.upper() not in DEFAULT_STOCK_SYMBOLS:
            return None
        name = str(item.get("name") or symbol)
        return InstrumentOut(
            instrument_key=key,
            symbol=symbol,
            name=name,
            exchange="NSE",
            segment="EQUITY",
            demo_only=False,
            has_meaningful_volume=True,
            volume_label="Upstox traded share volume",
        )
    return None


def normalize_candles(raw_candles: Any, *, has_meaningful_volume: bool) -> list[dict[str, Any]]:
    """Convert Upstox V3 tuples to unique ascending epoch-second candles.

    Upstox tuple format: [timestamp, open, high, low, close, volume, open_interest].
    Index volume is intentionally omitted because it is not traded share volume.
    """
    if not isinstance(raw_candles, list):
        raise ValueError("Upstox response candles must be a list")
    by_time: dict[int, dict[str, Any]] = {}
    for row in raw_candles:
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            raise ValueError("Upstox returned a malformed candle tuple")
        timestamp_value = row[0]
        if not isinstance(timestamp_value, str):
            raise ValueError("Upstox candle timestamp was not an ISO datetime")
        try:
            parsed = datetime.fromisoformat(timestamp_value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Upstox returned an invalid candle timestamp") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("Upstox candle timestamp must include a timezone offset")
        stamp = int(parsed.astimezone(timezone.utc).timestamp())
        try:
            open_price, high_price, low_price, close_price = (float(row[index]) for index in range(1, 5))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Upstox returned a non-numeric OHLC value") from exc
        prices = (open_price, high_price, low_price, close_price)
        if not all(math.isfinite(value) for value in prices):
            raise ValueError("Upstox returned a non-finite OHLC value")
        if high_price < max(open_price, close_price, low_price) or low_price > min(open_price, close_price, high_price):
            raise ValueError("Upstox returned invalid OHLC bounds")
        volume: int | None = None
        if has_meaningful_volume and len(row) > 5 and row[5] is not None:
            try:
                candidate = float(row[5])
                if math.isfinite(candidate) and candidate >= 0:
                    volume = int(candidate)
            except (TypeError, ValueError, OverflowError):
                volume = None
        by_time[stamp] = {
            "time": stamp,
            "open": open_price,
            "high": high_price,
            "low": low_price,
            "close": close_price,
            "volume": volume,
        }
    return [by_time[stamp] for stamp in sorted(by_time)]


def _extract_raw_candles(payload: Any) -> list[Any]:
    """Validate Upstox V3 candle response envelope without fabricating empty lists on missing keys."""
    if not isinstance(payload, dict) or payload.get("status") != "success":
        raise ValueError("Upstox response status was not success")
    data = payload.get("data")
    if not isinstance(data, dict) or "candles" not in data:
        raise ValueError("Upstox response missing data.candles field")
    raw_candles = data["candles"]
    if not isinstance(raw_candles, list):
        raise ValueError("Upstox response data.candles must be a list")
    return raw_candles


def _add_calendar_months(d: date, months: int) -> date:
    """Advance `d` by `months` calendar months, clamping the day to the target month's length."""
    total_month = (d.month - 1) + months
    year = d.year + (total_month // 12)
    month = (total_month % 12) + 1
    max_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(d.day, max_day))


def _build_date_chunks(interval: Interval, start_date: date, end_date: date) -> list[tuple[date, date]]:
    """Split [start_date, end_date] according to Upstox API V3 calendar-month retrieval windows.

    Upstox V3 enforces exact calendar-month bounds (1 month for 1m..15m, 3 months / 1 quarter
    for 30m..1h, and 120 months / 10 years for 1d) rather than fixed 30/90-day counts, which
    would exceed 1 calendar month when spanning February (e.g. 2023-02-23 -> 2023-03-24).
    """
    if interval == "1d":
        max_months = 120
    elif interval in ("30m", "1h"):
        max_months = 3
    else:
        max_months = 1

    chunks: list[tuple[date, date]] = []
    cur_start = start_date
    while cur_start <= end_date:
        cur_end = min(_add_calendar_months(cur_start, max_months), end_date)
        chunks.append((cur_start, cur_end))
        cur_start = cur_end + timedelta(days=1)
    return chunks


class UpstoxClient:
    def __init__(
        self,
        access_token: str,
        *,
        api_base_url: str = "https://api.upstox.com",
        instrument_master_url: str = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz",
        timeout_seconds: float = 15,
        cache_seconds: int = 6 * 60 * 60,
        transport: httpx.BaseTransport | httpx.AsyncBaseTransport | None = None,
        rate_limiter: UpstoxRateLimiter | None = None,
    ) -> None:
        self._access_token = access_token.strip()
        self._api_base_url = api_base_url.rstrip("/")
        self._instrument_master_url = instrument_master_url
        self._timeout_seconds = timeout_seconds
        self._cache_seconds = cache_seconds
        self._transport = transport
        self._explicit_rate_limiter = rate_limiter is not None
        if rate_limiter is not None:
            self._rate_limiter = rate_limiter
        elif transport is not None:
            # Isolated limiter for mock transport tests to avoid cross-test pollution
            self._rate_limiter = UpstoxRateLimiter(max_retries=0)
        else:
            self._rate_limiter = default_rate_limiter
        self._instruments_cache: list[InstrumentOut] | None = None
        self._master_cache: list[dict[str, Any]] | None = None
        self._instruments_cache_until = 0.0
        self._history_lock = threading.Lock()
        self._async_history_locks: dict[int, asyncio.Lock] = {}
        self._history_cache: dict[tuple[str, str, str], tuple[float, tuple[date, str, list[dict[str, Any]], str | None]]] = {}

        # Pooled HTTP clients for connection reuse across sync and async execution paths
        self._client_lock = threading.Lock()
        self._sync_client: httpx.Client | None = None
        self._async_client: httpx.AsyncClient | None = None
        self._async_client_loop: asyncio.AbstractEventLoop | None = None

    @property
    def configured(self) -> bool:
        return bool(self._access_token)

    @property
    def rate_limit_cooldown_remaining(self) -> float:
        """Seconds remaining in a local 429 cooldown, without exposing secrets."""
        return self._rate_limiter.cooldown_remaining

    def _get_sync_client(self) -> httpx.Client:
        with self._client_lock:
            if self._sync_client is None or self._sync_client.is_closed:
                sync_transport = self._transport if isinstance(self._transport, httpx.BaseTransport) else None
                self._sync_client = httpx.Client(
                    timeout=self._timeout_seconds,
                    follow_redirects=True,
                    transport=sync_transport,
                    limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
                )
            return self._sync_client

    def _get_async_client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        with self._client_lock:
            if (
                self._async_client is None
                or self._async_client.is_closed
                or self._async_client_loop is not loop
            ):
                async_transport = self._transport if isinstance(self._transport, httpx.AsyncBaseTransport) else None
                self._async_client = httpx.AsyncClient(
                    timeout=self._timeout_seconds,
                    follow_redirects=True,
                    transport=async_transport,
                    limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
                )
                self._async_client_loop = loop
            return self._async_client

    def close(self) -> None:
        """Close pooled synchronous HTTP client."""
        with self._client_lock:
            client = self._sync_client
            self._sync_client = None
        if client is not None and not client.is_closed:
            client.close()

    async def aclose(self) -> None:
        """Close pooled asynchronous HTTP client cleanly on shutdown."""
        with self._client_lock:
            aclient = self._async_client
            self._async_client = None
            self._async_client_loop = None
        if aclient is not None and not aclient.is_closed:
            await aclient.aclose()

    def _parse_feed_authorize_response(self, response: httpx.Response) -> str:
        try:
            payload = response.json()
            if payload.get("status") != "success":
                raise ValueError("authorization status not successful")
            uri = payload.get("data", {}).get("authorized_redirect_uri")
        except (ValueError, TypeError, AttributeError) as exc:
            logger.warning("Unable to parse Upstox feed authorization response (%s)", type(exc).__name__)
            raise UpstoxProviderError(502, "Upstox did not return a valid authorized market-feed URL.") from exc
        if not isinstance(uri, str) or not uri.startswith("wss://"):
            raise UpstoxProviderError(502, "Upstox returned an invalid market-feed WebSocket URL.")
        return uri

    def authorize_market_feed(self) -> str:
        """Return Upstox's one-use authorized V3 WebSocket URL without logging it."""
        self._require_token()
        response = self._get(f"{self._api_base_url}/v3/feed/market-data-feed/authorize", auth=True)
        return self._parse_feed_authorize_response(response)

    async def aauthorize_market_feed(self) -> str:
        """Asynchronously authorize Upstox V3 WebSocket URL without blocking the event loop."""
        self._require_token()
        response = await self._aget(f"{self._api_base_url}/v3/feed/market-data-feed/authorize", auth=True)
        return self._parse_feed_authorize_response(response)

    def _require_token(self) -> None:
        if not self._access_token:
            raise UpstoxProviderError(
                503,
                "Upstox mode is selected but UPSTOX_ACCESS_TOKEN is missing. Create an Analytics Token in Upstox Developer Apps and store it in backend/.env; never put it in frontend code or chat.",
            )

    def _slot_acquire_timeout(self) -> float:
        if self._explicit_rate_limiter:
            return self._timeout_seconds * 2
        return max(self._timeout_seconds * 2, 65.0)

    def _wait_for_authenticated_request_slot(self) -> float:
        """Acquire a slot in the centralized multi-window rate limiter (sync)."""
        if self._transport is not None and not self._explicit_rate_limiter:
            return 0.0
        try:
            return self._rate_limiter.acquire(timeout=self._slot_acquire_timeout())
        except RateLimitExceededError as exc:
            raise UpstoxProviderError(
                429,
                f"Upstox rate-limit queue timeout exceeded. Retry in about {max(1, int(exc.retry_after))} seconds.",
            ) from exc

    async def _await_authenticated_request_slot(self) -> float:
        """Acquire a slot in the centralized multi-window rate limiter (non-blocking async)."""
        if self._transport is not None and not self._explicit_rate_limiter:
            return 0.0
        try:
            return await self._rate_limiter.acquire_async(timeout=self._slot_acquire_timeout())
        except RateLimitExceededError as exc:
            raise UpstoxProviderError(
                429,
                f"Upstox rate-limit queue timeout exceeded. Retry in about {max(1, int(exc.retry_after))} seconds.",
            ) from exc

    def _check_rate_limit_cooldown(self) -> None:
        remaining = self._rate_limiter.cooldown_remaining
        if remaining > 0:
            raise UpstoxProviderError(429, f"Upstox rate-limit cooldown active; request was not sent. Retry in about {max(1, int(remaining))} seconds.")

    @staticmethod
    def _extract_safe_error_hint(response: httpx.Response) -> str:
        """Extract a short, credential-safe Upstox error code/summary from a 4xx JSON envelope."""
        try:
            payload = response.json()
        except Exception:
            return ""
        if not isinstance(payload, dict):
            return ""
        errors = payload.get("errors")
        if not isinstance(errors, list) or not errors or not isinstance(errors[0], dict):
            return ""
        raw_code = str(errors[0].get("errorCode") or errors[0].get("error_code") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{2,32}", raw_code):
            return ""
        raw_msg = str(errors[0].get("message") or "").strip()
        lowered = raw_msg.lower()
        if (
            raw_msg
            and len(raw_msg) <= 80
            and re.fullmatch(r"[A-Za-z0-9 ,._:/()-]+", raw_msg)
            and not any(word in lowered for word in ("token", "bearer", "auth", "secret", "password"))
        ):
            return f", {raw_code}: {raw_msg}"
        return f", {raw_code}"

    def _handle_error_status(self, response: httpx.Response, *, auth: bool) -> None:
        if response.status_code in (401, 403):
            if auth:
                raise UpstoxProviderError(401, "Upstox rejected the Analytics Token. Verify it in Upstox Developer Apps, update backend/.env, and restart FastAPI.")
            raise UpstoxProviderError(502, "Access to the public Upstox instrument master was denied. Check the configured instrument-master URL and network access.")
        if response.status_code >= 500:
            raise UpstoxProviderError(502, "Upstox is temporarily unavailable. Retry later.")
        if response.status_code >= 400:
            # Don't display raw upstream response bodies/headers; only include a validated
            # alphanumeric Upstox error code / short diagnostic hint when present.
            hint = self._extract_safe_error_hint(response)
            raise UpstoxProviderError(422, f"Upstox rejected the request (HTTP {response.status_code}{hint}). Check the instrument and date range.")

    def _get(self, url: str, *, auth: bool) -> httpx.Response:
        headers = {"Accept": "application/json"}
        if auth:
            self._require_token()
            headers["Authorization"] = f"Bearer {self._access_token}"

        max_attempts = (self._rate_limiter.max_retries + 1) if auth else 1
        self._check_rate_limit_cooldown()
        client = self._get_sync_client()

        for attempt in range(max_attempts):
            if auth:
                waited_s = self._wait_for_authenticated_request_slot()
                if waited_s > 0:
                    metrics.record_rate_limit_wait(waited_s * 1000)

            t0 = monotonic_time.monotonic()
            try:
                response = client.get(url, headers=headers)
                duration_ms = (monotonic_time.monotonic() - t0) * 1000
                metrics.record_upstream_call(duration_ms, response.status_code)
            except httpx.TimeoutException as exc:
                duration_ms = (monotonic_time.monotonic() - t0) * 1000
                metrics.record_upstream_call(duration_ms, 504)
                raise UpstoxProviderError(504, "Upstox request timed out. Check connectivity and retry.") from exc
            except httpx.HTTPError as exc:
                duration_ms = (monotonic_time.monotonic() - t0) * 1000
                metrics.record_upstream_call(duration_ms, 502)
                logger.warning("Upstox HTTP transport failed (%s)", type(exc).__name__)
                raise UpstoxProviderError(502, "Unable to reach Upstox. Check the network and try again.") from exc

            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After", "")
                try:
                    retry_after_val = float(retry_after) if retry_after else None
                except ValueError:
                    retry_after_val = None

                cooldown_seconds = self._rate_limiter.record_429(retry_after_val)
                metrics.record_retry()

                if attempt < max_attempts - 1:
                    logger.warning("Upstox 429 received (attempt %d/%d); backing off for %.2fs", attempt + 1, max_attempts, cooldown_seconds)
                    if self._transport is None:
                        monotonic_time.sleep(min(cooldown_seconds, 15.0))
                    else:
                        with self._rate_limiter._cooldown_lock:
                            self._rate_limiter._cooldown_until = 0.0
                    continue
                raise UpstoxProviderError(429, f"Upstox rate limit reached after {max_attempts} attempts. Requests are paused for about {int(cooldown_seconds)} seconds.")

            self._handle_error_status(response, auth=auth)
            return response

        raise UpstoxProviderError(429, "Upstox rate limit exceeded; max retries reached.")

    async def _aget(self, url: str, *, auth: bool) -> httpx.Response:
        """Genuinely asynchronous HTTP GET using pooled httpx.AsyncClient and non-blocking rate limiting."""
        if self._transport is not None and not isinstance(self._transport, httpx.AsyncBaseTransport):
            return await asyncio.to_thread(self._get, url, auth=auth)

        headers = {"Accept": "application/json"}
        if auth:
            self._require_token()
            headers["Authorization"] = f"Bearer {self._access_token}"

        max_attempts = (self._rate_limiter.max_retries + 1) if auth else 1
        self._check_rate_limit_cooldown()
        aclient = self._get_async_client()

        for attempt in range(max_attempts):
            if auth:
                waited_s = await self._await_authenticated_request_slot()
                if waited_s > 0:
                    metrics.record_rate_limit_wait(waited_s * 1000)

            t0 = monotonic_time.monotonic()
            try:
                response = await aclient.get(url, headers=headers)
                duration_ms = (monotonic_time.monotonic() - t0) * 1000
                metrics.record_upstream_call(duration_ms, response.status_code)
            except asyncio.CancelledError:
                raise
            except httpx.TimeoutException as exc:
                duration_ms = (monotonic_time.monotonic() - t0) * 1000
                metrics.record_upstream_call(duration_ms, 504)
                raise UpstoxProviderError(504, "Upstox request timed out. Check connectivity and retry.") from exc
            except httpx.HTTPError as exc:
                duration_ms = (monotonic_time.monotonic() - t0) * 1000
                metrics.record_upstream_call(duration_ms, 502)
                logger.warning("Upstox async HTTP transport failed (%s)", type(exc).__name__)
                raise UpstoxProviderError(502, "Unable to reach Upstox. Check the network and try again.") from exc

            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After", "")
                try:
                    retry_after_val = float(retry_after) if retry_after else None
                except ValueError:
                    retry_after_val = None

                cooldown_seconds = self._rate_limiter.record_429(retry_after_val)
                metrics.record_retry()

                if attempt < max_attempts - 1:
                    logger.warning("Upstox 429 received (attempt %d/%d); async backoff for %.2fs", attempt + 1, max_attempts, cooldown_seconds)
                    if self._transport is None:
                        await asyncio.sleep(min(cooldown_seconds, 15.0))
                    else:
                        with self._rate_limiter._cooldown_lock:
                            self._rate_limiter._cooldown_until = 0.0
                    continue
                raise UpstoxProviderError(429, f"Upstox rate limit reached after {max_attempts} attempts. Requests are paused for about {int(cooldown_seconds)} seconds.")

            self._handle_error_status(response, auth=auth)
            return response

        raise UpstoxProviderError(429, "Upstox rate limit exceeded; max retries reached.")

    def _populate_master_caches(self, content: bytes, extra_records: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        try:
            parsed = _master_payload(content)
        except UpstoxProviderError:
            raise
        except (json.JSONDecodeError, UnicodeDecodeError, gzip.BadGzipFile, OSError, ValueError) as exc:
            logger.warning("Unable to parse Upstox instrument master (%s)", type(exc).__name__)
            raise UpstoxProviderError(502, "Unable to parse the current Upstox NSE instrument master.") from exc

        if extra_records:
            parsed = parsed + extra_records

        def priority(dto: InstrumentOut) -> tuple[int, str]:
            symbol = _normalized(dto.symbol)
            if symbol == "NIFTY50":
                return (0, symbol)
            if symbol in {"BANKNIFTY", "NIFTYBANK"} or _normalized(dto.name) in {"NIFTYBANK", "NIFTY BANK"}:
                return (1, symbol)
            if symbol == "SENSEX":
                return (2, symbol)
            if symbol == "BANKEX":
                return (3, symbol)
            if symbol in {"FINNIFTY", "NIFTYFINSERVICE"}:
                return (4, symbol)
            if symbol in {"MIDCPNIFTY", "NIFTYMIDSELECT"}:
                return (5, symbol)
            if symbol == "DOWJONES":
                return (6, symbol)
            if symbol in {"SP500", "SANDP500"}:
                return (7, symbol)
            if symbol in {"NASDAQ100", "NASDAQ"}:
                return (8, symbol)
            if "VIX" in symbol:
                return (9, symbol)
            if dto.segment == "INDEX":
                return (10, symbol)
            return (11, symbol)

        dedup: dict[str, InstrumentOut] = {}
        for g in GLOBAL_INDICES:
            dedup.setdefault(g.instrument_key, g)
        for record in parsed:
            dto = _map_instrument(record)
            if dto:
                dedup.setdefault(dto.instrument_key, dto)
        self._master_cache = parsed
        self._instruments_cache = sorted(dedup.values(), key=priority)
        self._instruments_cache_until = monotonic_time.monotonic() + self._cache_seconds
        return self._master_cache

    def _read_disk_master_cache(self, cache_path: Path, max_age_seconds: float | None = 86400) -> bytes | None:
        if not cache_path.exists():
            return None
        try:
            if max_age_seconds is not None:
                age_seconds = monotonic_time.time() - cache_path.stat().st_mtime
                if age_seconds >= max_age_seconds:
                    return None
            return cache_path.read_bytes()
        except OSError:
            return None

    def _write_disk_master_cache(self, cache_path: Path, content: bytes) -> None:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_bytes(content)
        except OSError as write_err:
            logger.debug("Could not write instrument master cache: %s", write_err)

    def instrument_master(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        if not force_refresh and self._master_cache is not None and monotonic_time.monotonic() < self._instruments_cache_until:
            return self._master_cache

        content: bytes | None = None
        cache_path = Path(__file__).resolve().parents[2] / ".cache" / "NSE.json.gz"
        can_use_cache = not force_refresh and self._transport is None and "assets.upstox.com" in self._instrument_master_url
        if can_use_cache:
            content = self._read_disk_master_cache(cache_path, max_age_seconds=86400)

        if content is None:
            try:
                response = self._get(self._instrument_master_url, auth=False)
                content = response.content
                if can_use_cache:
                    self._write_disk_master_cache(cache_path, content)
            except UpstoxProviderError:
                if can_use_cache:
                    content = self._read_disk_master_cache(cache_path, max_age_seconds=None)
                    if content is not None:
                        logger.warning("Upstox network unavailable; using cached instrument master from %s", cache_path)
                    else:
                        raise
                else:
                    raise

        extra_bse: list[dict[str, Any]] = []
        if can_use_cache:
            bse_cache_path = Path(__file__).resolve().parents[2] / ".cache" / "BSE.json.gz"
            bse_content = self._read_disk_master_cache(bse_cache_path, max_age_seconds=86400)
            if bse_content is None:
                try:
                    bse_resp = self._get("https://assets.upstox.com/market-quote/instruments/exchange/BSE.json.gz", auth=False)
                    bse_content = bse_resp.content
                    self._write_disk_master_cache(bse_cache_path, bse_content)
                except Exception as bse_err:
                    logger.debug("Could not fetch BSE master live: %s", bse_err)
                    bse_content = self._read_disk_master_cache(bse_cache_path, max_age_seconds=None)
            if bse_content:
                try:
                    extra_bse = _master_payload(bse_content)
                except Exception as bse_parse_err:
                    logger.debug("Could not parse BSE master: %s", bse_parse_err)

        return self._populate_master_caches(content, extra_records=extra_bse)

    async def ainstrument_master(self, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Asynchronously load NSE + BSE instrument masters, offloading disk I/O and gzip/JSON parsing."""
        if not force_refresh and self._master_cache is not None and monotonic_time.monotonic() < self._instruments_cache_until:
            return self._master_cache

        content: bytes | None = None
        cache_path = Path(__file__).resolve().parents[2] / ".cache" / "NSE.json.gz"
        can_use_cache = not force_refresh and self._transport is None and "assets.upstox.com" in self._instrument_master_url
        if can_use_cache:
            content = await asyncio.to_thread(self._read_disk_master_cache, cache_path, 86400)

        if content is None:
            try:
                response = await self._aget(self._instrument_master_url, auth=False)
                content = response.content
                if can_use_cache:
                    await asyncio.to_thread(self._write_disk_master_cache, cache_path, content)
            except UpstoxProviderError:
                if can_use_cache:
                    content = await asyncio.to_thread(self._read_disk_master_cache, cache_path, None)
                    if content is not None:
                        logger.warning("Upstox network unavailable; using cached instrument master from %s", cache_path)
                    else:
                        raise
                else:
                    raise

        extra_bse: list[dict[str, Any]] = []
        if can_use_cache:
            bse_cache_path = Path(__file__).resolve().parents[2] / ".cache" / "BSE.json.gz"
            bse_content = await asyncio.to_thread(self._read_disk_master_cache, bse_cache_path, 86400)
            if bse_content is None:
                try:
                    bse_resp = await self._aget("https://assets.upstox.com/market-quote/instruments/exchange/BSE.json.gz", auth=False)
                    bse_content = bse_resp.content
                    await asyncio.to_thread(self._write_disk_master_cache, bse_cache_path, bse_content)
                except Exception as bse_err:
                    logger.debug("Could not fetch BSE master live: %s", bse_err)
                    bse_content = await asyncio.to_thread(self._read_disk_master_cache, bse_cache_path, None)
            if bse_content:
                try:
                    extra_bse = await asyncio.to_thread(_master_payload, bse_content)
                except Exception as bse_parse_err:
                    logger.debug("Could not parse BSE master: %s", bse_parse_err)

        return self._populate_master_caches(content, extra_records=extra_bse)

    def list_instruments(self) -> list[InstrumentOut]:
        self.instrument_master()
        assert self._instruments_cache is not None
        if not self._instruments_cache:
            raise UpstoxProviderError(502, "No supported NSE indices or selected equities were found in the current Upstox instrument master.")
        return self._instruments_cache

    async def alist_instruments(self) -> list[InstrumentOut]:
        await self.ainstrument_master()
        assert self._instruments_cache is not None
        if not self._instruments_cache:
            raise UpstoxProviderError(502, "No supported NSE indices or selected equities were found in the current Upstox instrument master.")
        return self._instruments_cache

    def _lookup_cached_instrument(self, instrument_key: str) -> InstrumentOut:
        for item in GLOBAL_INDICES:
            if item.instrument_key == instrument_key:
                return item
        if self._instruments_cache is not None:
            for item in self._instruments_cache:
                if item.instrument_key == instrument_key:
                    return item
        if self._master_cache:
            for record in self._master_cache:
                if record.get("instrument_key") == instrument_key:
                    name = str(record.get("name") or record.get("trading_symbol") or instrument_key)
                    symbol = str(record.get("trading_symbol") or name)
                    seg = str(record.get("segment") or "")
                    is_index = seg in ("NSE_INDEX", "BSE_INDEX") or record.get("instrument_type") == "INDEX"
                    return InstrumentOut(
                        instrument_key=instrument_key,
                        symbol=symbol,
                        name=name,
                        exchange=str(record.get("exchange") or ("BSE" if "BSE" in seg else "NSE")),
                        segment="INDEX" if is_index else "EQUITY",
                        demo_only=False,
                        has_meaningful_volume=not is_index,
                        volume_label=None if is_index else "Upstox traded share volume",
                    )

        # Fallback: support symbol-keyed lookups such as NSE_EQ|RELIANCE saved by legacy runs
        if "|" in instrument_key:
            seg_prefix, sym_part = instrument_key.split("|", 1)
            target_sym = sym_part.strip().upper()
            target_seg = seg_prefix.strip().upper()
            if self._instruments_cache is not None:
                for item in self._instruments_cache:
                    if item.symbol.upper() == target_sym and (
                        (target_seg == "NSE_EQ" and item.segment == "EQUITY")
                        or (target_seg in ("NSE_INDEX", "BSE_INDEX") and item.segment == "INDEX")
                    ):
                        return item
            if self._master_cache:
                for record in self._master_cache:
                    rec_seg = str(record.get("segment") or "").upper()
                    rec_sym = str(record.get("trading_symbol") or "").upper()
                    rec_type = str(record.get("instrument_type") or "").upper()
                    if rec_sym == target_sym and rec_seg == target_seg and rec_type in ("EQ", "INDEX"):
                        canonical_key = str(record.get("instrument_key") or instrument_key)
                        name = str(record.get("name") or rec_sym or canonical_key)
                        is_index = rec_seg in ("NSE_INDEX", "BSE_INDEX") or rec_type == "INDEX"
                        return InstrumentOut(
                            instrument_key=canonical_key,
                            symbol=str(record.get("trading_symbol") or name),
                            name=name,
                            exchange=str(record.get("exchange") or ("BSE" if "BSE" in rec_seg else "NSE")),
                            segment="INDEX" if is_index else "EQUITY",
                            demo_only=False,
                            has_meaningful_volume=not is_index,
                            volume_label=None if is_index else "Upstox traded share volume",
                        )

        raise UpstoxProviderError(404, "Instrument key was not found in the current Upstox instrument master. Refresh the instrument list and select a supported index or equity.")

    def resolve_instrument(self, instrument_key: str) -> InstrumentOut:
        self.list_instruments()
        return self._lookup_cached_instrument(instrument_key)

    async def aresolve_instrument(self, instrument_key: str) -> InstrumentOut:
        await self.alist_instruments()
        return self._lookup_cached_instrument(instrument_key)

    def _build_date_url(self, instrument: InstrumentOut, interval: Interval, session_date: date) -> tuple[str, str]:
        encoded_key = quote(instrument.instrument_key, safe="")
        is_today = session_date == datetime.now(IST).date()
        if interval == "1d":
            iso_date = session_date.isoformat()
            path = f"/v3/historical-candle/{encoded_key}/days/1/{iso_date}/{iso_date}"
            source = "upstox_historical"
        elif is_today:
            minutes = INTERVAL_TO_MINUTES.get(interval, 1)
            path = f"/v3/historical-candle/intraday/{encoded_key}/minutes/{minutes}"
            source = "upstox_intraday"
        else:
            minutes = INTERVAL_TO_MINUTES.get(interval, 1)
            iso_date = session_date.isoformat()
            path = f"/v3/historical-candle/{encoded_key}/minutes/{minutes}/{iso_date}/{iso_date}"
            source = "upstox_historical"
        return f"{self._api_base_url}{path}", source

    def _parse_candle_response(self, response: httpx.Response, *, has_meaningful_volume: bool) -> list[dict[str, Any]]:
        try:
            payload = response.json()
            raw_candles = _extract_raw_candles(payload)
            return normalize_candles(raw_candles, has_meaningful_volume=has_meaningful_volume)
        except (ValueError, TypeError, AttributeError) as exc:
            logger.warning("Unable to normalize Upstox candle response (%s)", type(exc).__name__)
            raise UpstoxProviderError(502, "Upstox returned an unexpected candle response. No chart data was displayed.") from exc

    def _fetch_date(self, instrument: InstrumentOut, interval: Interval, session_date: date) -> tuple[list[dict[str, Any]], str]:
        url, source = self._build_date_url(instrument, interval, session_date)
        response = self._get(url, auth=True)
        candles = self._parse_candle_response(response, has_meaningful_volume=instrument.has_meaningful_volume)
        return candles, source

    async def _afetch_date(self, instrument: InstrumentOut, interval: Interval, session_date: date) -> tuple[list[dict[str, Any]], str]:
        url, source = self._build_date_url(instrument, interval, session_date)
        response = await self._aget(url, auth=True)
        candles = self._parse_candle_response(response, has_meaningful_volume=instrument.has_meaningful_volume)
        return candles, source

    def _fetch_chunk(
        self,
        instrument: InstrumentOut,
        interval: Interval,
        from_date: date,
        to_date: date,
    ) -> list[dict[str, Any]]:
        """Fetch candles for a date range chunk without swallowing HTTP/provider failures."""
        encoded_key = quote(instrument.instrument_key, safe="")
        today = datetime.now(IST).date()
        candles: list[dict[str, Any]] = []

        if interval == "1d":
            if from_date <= min(to_date, today):
                eff_to = min(to_date, today)
                path = f"/v3/historical-candle/{encoded_key}/days/1/{eff_to.isoformat()}/{from_date.isoformat()}"
                response = self._get(f"{self._api_base_url}{path}", auth=True)
                candles = self._parse_candle_response(response, has_meaningful_volume=instrument.has_meaningful_volume)
            return candles

        minutes = INTERVAL_TO_MINUTES.get(interval, 1)
        hist_to = min(to_date, today - timedelta(days=1))
        if from_date <= hist_to:
            path = f"/v3/historical-candle/{encoded_key}/minutes/{minutes}/{hist_to.isoformat()}/{from_date.isoformat()}"
            response = self._get(f"{self._api_base_url}{path}", auth=True)
            candles = self._parse_candle_response(response, has_meaningful_volume=instrument.has_meaningful_volume)

        # Merge today's intraday snapshot if today falls within [from_date, to_date].
        # Any provider failure on today's fetch propagates so incomplete ranges are never cached.
        if from_date <= today <= to_date:
            today_candles, _ = self._fetch_date(instrument, interval, today)
            by_t = {c["time"]: c for c in candles}
            for c in today_candles:
                by_t[c["time"]] = c
            candles = [by_t[t] for t in sorted(by_t)]

        return candles

    async def _afetch_chunk(
        self,
        instrument: InstrumentOut,
        interval: Interval,
        from_date: date,
        to_date: date,
    ) -> list[dict[str, Any]]:
        """Asynchronously fetch candles for a date range chunk without swallowing failures."""
        encoded_key = quote(instrument.instrument_key, safe="")
        today = datetime.now(IST).date()
        candles: list[dict[str, Any]] = []

        if interval == "1d":
            if from_date <= min(to_date, today):
                eff_to = min(to_date, today)
                path = f"/v3/historical-candle/{encoded_key}/days/1/{eff_to.isoformat()}/{from_date.isoformat()}"
                response = await self._aget(f"{self._api_base_url}{path}", auth=True)
                candles = self._parse_candle_response(response, has_meaningful_volume=instrument.has_meaningful_volume)
            return candles

        minutes = INTERVAL_TO_MINUTES.get(interval, 1)
        hist_to = min(to_date, today - timedelta(days=1))
        if from_date <= hist_to:
            path = f"/v3/historical-candle/{encoded_key}/minutes/{minutes}/{hist_to.isoformat()}/{from_date.isoformat()}"
            response = await self._aget(f"{self._api_base_url}{path}", auth=True)
            candles = self._parse_candle_response(response, has_meaningful_volume=instrument.has_meaningful_volume)

        if from_date <= today <= to_date:
            today_candles, _ = await self._afetch_date(instrument, interval, today)
            by_t = {c["time"]: c for c in candles}
            for c in today_candles:
                by_t[c["time"]] = c
            candles = [by_t[t] for t in sorted(by_t)]

        return candles

    def _clamp_intraday_date_range(
        self,
        interval: Interval,
        start_date: date,
        end_date: date,
    ) -> tuple[date, date]:
        """Clamp pre-2022 intraday ranges to Upstox's actual intraday archive horizon (2022-01-01)."""
        if self._transport is None and interval != "1d":
            if end_date < UPSTOX_INTRADAY_MIN_DATE:
                raise UpstoxProviderError(
                    422,
                    f"Upstox API V3 provides intraday ({interval}) historical data starting from "
                    f"{UPSTOX_INTRADAY_MIN_DATE.isoformat()}. Choose an end date in 2022 or later "
                    "(or use the 1d timeframe for pre-2022 history).",
                )
            if start_date < UPSTOX_INTRADAY_MIN_DATE:
                logger.info(
                    "Clamping Upstox %s start_date from %s to intraday archive start %s",
                    interval,
                    start_date,
                    UPSTOX_INTRADAY_MIN_DATE,
                )
                start_date = UPSTOX_INTRADAY_MIN_DATE
        return start_date, end_date

    def fetch_date_range(
        self,
        instrument: InstrumentOut,
        interval: Interval,
        start_date: date,
        end_date: date,
    ) -> list[dict[str, Any]]:
        """Fetch and combine historical candles for a date range using optimal Upstox API chunks."""
        if start_date > end_date:
            return []
        start_date, end_date = self._clamp_intraday_date_range(interval, start_date, end_date)

        chunks = _build_date_chunks(interval, start_date, end_date)
        logger.info(
            "Fetching %s candles for %s in %d chunk(s) across %s -> %s",
            interval, instrument.symbol, len(chunks), start_date, end_date,
        )

        all_candles: list[dict[str, Any]] = []
        for c_from, c_to in chunks:
            chunk_candles = self._fetch_chunk(instrument, interval, c_from, c_to)
            all_candles.extend(chunk_candles)

        by_time = {c["time"]: c for c in all_candles}
        return [by_time[t] for t in sorted(by_time)]

    async def afetch_date_range(
        self,
        instrument: InstrumentOut,
        interval: Interval,
        start_date: date,
        end_date: date,
    ) -> list[dict[str, Any]]:
        """Asynchronously fetch and combine historical candles across optimal Upstox API chunks."""
        if start_date > end_date:
            return []
        start_date, end_date = self._clamp_intraday_date_range(interval, start_date, end_date)

        chunks = _build_date_chunks(interval, start_date, end_date)
        logger.info(
            "Async fetching %s candles for %s in %d chunk(s) across %s -> %s",
            interval, instrument.symbol, len(chunks), start_date, end_date,
        )

        all_candles: list[dict[str, Any]] = []
        for c_from, c_to in chunks:
            chunk_candles = await self._afetch_chunk(instrument, interval, c_from, c_to)
            all_candles.extend(chunk_candles)

        by_time = {c["time"]: c for c in all_candles}
        return [by_time[t] for t in sorted(by_time)]

    def _store_history_snapshot(
        self,
        key: tuple[str, str, str],
        result: tuple[date, str, list[dict[str, Any]], str | None],
    ) -> None:
        stored = (result[0], result[1], [dict(c) for c in result[2]], result[3])
        self._history_cache[key] = (monotonic_time.monotonic(), stored)
        if len(self._history_cache) > 64:
            oldest = sorted(self._history_cache.items(), key=lambda item: item[1][0])[:16]
            for old_key, _ in oldest:
                self._history_cache.pop(old_key, None)

    def fetch_history(
        self,
        instrument: InstrumentOut,
        interval: Interval,
        requested_date: date | None,
    ) -> tuple[date, str, list[dict[str, Any]], str | None]:
        """Return cached or freshly fetched session history (sync)."""
        today = datetime.now(IST).date()
        cache_date = "latest" if requested_date is None else requested_date.isoformat()
        key = (instrument.instrument_key, interval, cache_date)
        ttl_seconds = 5.0 if cache_date == "latest" or requested_date == today else 60.0
        with self._history_lock:
            now = monotonic_time.monotonic()
            cached = self._history_cache.get(key)
            if cached and now - cached[0] < ttl_seconds:
                result = cached[1]
                return result[0], result[1], [dict(c) for c in result[2]], result[3]

            result = self._fetch_history_uncached(instrument, interval, requested_date)
            self._store_history_snapshot(key, result)
            return result[0], result[1], [dict(c) for c in result[2]], result[3]

    async def afetch_history(
        self,
        instrument: InstrumentOut,
        interval: Interval,
        requested_date: date | None,
    ) -> tuple[date, str, list[dict[str, Any]], str | None]:
        """Return cached or freshly fetched session history (non-blocking async)."""
        today = datetime.now(IST).date()
        cache_date = "latest" if requested_date is None else requested_date.isoformat()
        key = (instrument.instrument_key, interval, cache_date)
        ttl_seconds = 5.0 if cache_date == "latest" or requested_date == today else 60.0

        loop_id = id(asyncio.get_running_loop())
        async_lock = self._async_history_locks.get(loop_id)
        if async_lock is None:
            async_lock = asyncio.Lock()
            self._async_history_locks[loop_id] = async_lock

        async with async_lock:
            with self._history_lock:
                now = monotonic_time.monotonic()
                cached = self._history_cache.get(key)
                if cached and now - cached[0] < ttl_seconds:
                    result = cached[1]
                    return result[0], result[1], [dict(c) for c in result[2]], result[3]

            result = await self._afetch_history_uncached(instrument, interval, requested_date)
            with self._history_lock:
                self._store_history_snapshot(key, result)
            return result[0], result[1], [dict(c) for c in result[2]], result[3]

    def fetch_intraday_reconciliation(
        self, instrument: InstrumentOut, interval: Interval
    ) -> tuple[date, str, list[dict[str, Any]], str | None]:
        """Fetch today's official intraday snapshot for reconnect gap repair only."""
        today = datetime.now(IST).date()
        return self.fetch_history(instrument, interval, today)

    async def afetch_intraday_reconciliation(
        self, instrument: InstrumentOut, interval: Interval
    ) -> tuple[date, str, list[dict[str, Any]], str | None]:
        """Asynchronously fetch today's official intraday snapshot for reconnect gap repair."""
        today = datetime.now(IST).date()
        return await self.afetch_history(instrument, interval, today)

    def _fetch_history_uncached(
        self,
        instrument: InstrumentOut,
        interval: Interval,
        requested_date: date | None,
    ) -> tuple[date, str, list[dict[str, Any]], str | None]:
        """Return one session. With no date, use current session or probe recent sessions."""
        self._require_token()
        today = datetime.now(IST).date()
        if requested_date is not None:
            candles, source = self._fetch_date(instrument, interval, requested_date)
            message = None if candles else f"Upstox returned no candles for {requested_date.isoformat()}. The market may be closed or history may be unavailable for this instrument/date."
            return requested_date, source, candles, message

        if today.weekday() < 5:
            try:
                candles, source = self._fetch_date(instrument, interval, today)
                if candles:
                    return today, source, candles, None
            except UpstoxProviderError as exc:
                if exc.status_code != 422:
                    raise
                logger.info("No current-session Upstox candles; checking recent sessions (%s)", exc.status_code)
        source = "upstox_historical"
        for days_back in range(1, 15):
            candidate = today - timedelta(days=days_back)
            if candidate.weekday() >= 5:
                continue
            history, history_source = self._fetch_date(instrument, interval, candidate)
            if history:
                return candidate, history_source, history, (
                    f"No candles were returned for {today.isoformat()}; showing the latest session with data ({candidate.isoformat()}). This is historical data, not a live feed."
                )
        return today, source, [], f"No Upstox candles were found for the current date or the preceding 14 calendar days for {instrument.symbol}."

    async def _afetch_history_uncached(
        self,
        instrument: InstrumentOut,
        interval: Interval,
        requested_date: date | None,
    ) -> tuple[date, str, list[dict[str, Any]], str | None]:
        """Asynchronously return one session or probe recent sessions."""
        self._require_token()
        today = datetime.now(IST).date()
        if requested_date is not None:
            candles, source = await self._afetch_date(instrument, interval, requested_date)
            message = None if candles else f"Upstox returned no candles for {requested_date.isoformat()}. The market may be closed or history may be unavailable for this instrument/date."
            return requested_date, source, candles, message

        if today.weekday() < 5:
            try:
                candles, source = await self._afetch_date(instrument, interval, today)
                if candles:
                    return today, source, candles, None
            except UpstoxProviderError as exc:
                if exc.status_code != 422:
                    raise
                logger.info("No current-session Upstox candles; checking recent sessions (%s)", exc.status_code)
        source = "upstox_historical"
        for days_back in range(1, 15):
            candidate = today - timedelta(days=days_back)
            if candidate.weekday() >= 5:
                continue
            history, history_source = await self._afetch_date(instrument, interval, candidate)
            if history:
                return candidate, history_source, history, (
                    f"No candles were returned for {today.isoformat()}; showing the latest session with data ({candidate.isoformat()}). This is historical data, not a live feed."
                )
        return today, source, [], f"No Upstox candles were found for the current date or the preceding 14 calendar days for {instrument.symbol}."


