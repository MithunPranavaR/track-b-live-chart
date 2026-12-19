"""Provider-neutral data source contracts and concrete adapters for NSE Swing Engine.

Adapters strictly isolate external API / NSE archive formats from business logic:
- NiftyIndicesConstituentAdapter: official 10-index constituent CSVs (niftyindices.com)
- UpstoxMarketDataAdapter: read-only V3 daily/intraday candles, master JSON, V2 batch quotes
- NseDeliveryAdapter: official NSE sec_bhavdata_full CSV + MTO DAT delivery reports
- NseAuxiliaryFeedsAdapter: official NSE price bands/surveillance, F&O ban, F&O UDiFF BhavCopy, bulk/block deals
- SyntheticFixtureAdapter: explicitly labelled synthetic provider for deterministic tests ONLY

Security: zero credential logging, zero live order placement methods.
"""
from __future__ import annotations

import csv
import hashlib
import io
import logging
import math
import random
import re
import time
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from app import config
from app.providers.rate_limiter import RateLimitExceededError, UpstoxRateLimiter
from app.providers.upstox import UpstoxClient, UpstoxProviderError
from app.services.nse_swing.calendar_service import IST, default_calendar
from app.services.nse_swing.config_loader import ALLOWED_INDICES, INDEX_METADATA, get_index_meta, load_index_catalog

logger = logging.getLogger("market_lab.nse_swing.adapters")

PARSER_VERSION_CONSTITUENTS = "niftyindices_csv_v1.0"
PARSER_VERSION_UPSTOX_MASTER = "upstox_nse_master_json_v1.0"
PARSER_VERSION_UPSTOX_V3 = "upstox_v3_historical_v1.0"
PARSER_VERSION_NSE_DELIVERY = "nse_sec_bhavdata_full_v1.0"
PARSER_VERSION_NSE_MTO = "nse_mto_dat_v1.0"
PARSER_VERSION_NSE_AUX = "nse_archives_aux_v1.0"

_DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "*/*",
}


class SourceAuthError(RuntimeError):
    """Permanent 401/403 provider authentication failure — must NOT tight-loop retry."""


class SourceRateLimitError(RuntimeError):
    """HTTP 429 or provider rate-limit error — triggers cooldown & bounded retry."""

    def __init__(self, message: str, retry_after: float = 5.0):
        super().__init__(message)
        self.retry_after = retry_after


class SourceSchemaDriftError(ValueError):
    """Raised when an upstream file/JSON payload deviates from expected schema."""


class SourceNotPublishedError(RuntimeError):
    """Raised when an official daily archive has not been published yet for the trade date."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_symbol(raw: str | None) -> str:
    return re.sub(r"\s+", "", str(raw or "").strip().upper())


def normalize_isin(raw: str | None) -> str | None:
    s = re.sub(r"[^A-Z0-9]", "", str(raw or "").strip().upper())
    if len(s) == 12 and s.startswith("IN"):
        return s
    return None


def _to_decimal(val: Any) -> Decimal | None:
    if val is None or val == "" or str(val).strip() in {"-", "NA", "N/A", "null"}:
        return None
    try:
        d = Decimal(str(val).strip())
        if not d.is_finite():
            return None
        return d.quantize(Decimal("0.0001"))
    except (InvalidOperation, ValueError):
        return None


def _to_int(val: Any) -> int | None:
    if val is None or val == "" or str(val).strip() in {"-", "NA", "N/A"}:
        return None
    try:
        return int(float(str(val).strip().replace(",", "")))
    except ValueError:
        return None


def _to_float(val: Any) -> float | None:
    if val is None or val == "" or str(val).strip() in {"-", "NA", "N/A"}:
        return None
    try:
        f = float(str(val).strip().replace(",", ""))
        return f if math.isfinite(f) else None
    except ValueError:
        return None


# =============================================================================
# Normalized Data Contracts returned by Adapters
# =============================================================================


@dataclass(frozen=True)
class RawConstituentRow:
    source_symbol: str
    normalized_symbol: str
    company_name: str
    industry: str | None
    series: str
    isin: str | None
    weight_pct: float | None = None


@dataclass(frozen=True)
class ConstituentFetchResult:
    index_code: str
    source_name: str
    source_uri: str
    as_of_date: date | None
    observed_at: datetime
    checksum: str
    parser_version: str
    file_size_bytes: int
    rows: list[RawConstituentRow]
    rejected_rows: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RawDailyBar:
    trade_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    turnover: Decimal | None = None
    open_interest: int | None = None
    adjustment_status: str = "UNADJUSTED"
    source_id: str = "upstox_v3"
    source_as_of: datetime | None = None
    raw_hash: str = ""


@dataclass(frozen=True)
class RawIntradayBar:
    bar_start: datetime
    interval: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    vwap: Decimal | None = None
    vwap_source: str = "APPROXIMATE_BAR_VWAP"
    source_id: str = "upstox_v3"


@dataclass(frozen=True)
class RawDeliveryRow:
    symbol: str
    series: str
    trade_date: date
    total_traded_quantity: int
    deliverable_quantity: int
    published_delivery_pct: float | None
    calculated_delivery_pct: float | None
    traded_value: Decimal | None = None
    vwap: Decimal | None = None
    number_of_trades: int | None = None
    source_id: str = "nse_sec_bhavdata_full"
    raw_hash: str = ""


@dataclass(frozen=True)
class RawQuoteSnapshot:
    instrument_key: str
    last_price: float
    bid_price: float | None
    ask_price: float | None
    spread_pct: float | None
    volume: int
    as_of: datetime


@dataclass(frozen=True)
class InstrumentMasterSnapshot:
    provider: str
    source_uri: str
    checksum: str
    parser_version: str
    observed_at: datetime
    records: list[dict[str, Any]]


# =============================================================================
# Protocols
# =============================================================================


class IndexConstituentSource(Protocol):
    def fetch_constituents(self, index_code: str) -> ConstituentFetchResult: ...


class MarketDataProvider(Protocol):
    def get_instrument_master(self, *, force_refresh: bool = False) -> InstrumentMasterSnapshot: ...
    def get_daily_candles(self, instrument_key: str, start_date: date, end_date: date) -> list[RawDailyBar]: ...
    def get_intraday_candles(self, instrument_key: str, interval: str, start_date: date, end_date: date) -> list[RawIntradayBar]: ...
    def get_batch_quotes(self, instrument_keys: list[str]) -> dict[str, RawQuoteSnapshot]: ...
    def check_readiness(self) -> dict[str, Any]: ...


class DeliveryDataSource(Protocol):
    def fetch_delivery_report(self, trade_date: date) -> tuple[list[RawDeliveryRow], dict[str, Any]]: ...


# =============================================================================
# 1. Official Nifty Indices Constituent CSV Adapter
# =============================================================================


class NiftyIndicesConstituentAdapter:
    """Downloads and validates official constituent CSVs for the exact 10 configured indices."""

    REQUIRED_HEADERS = {"Company Name", "Symbol", "ISIN Code"}

    def __init__(self, *, timeout: float = 15.0, transport: httpx.BaseTransport | None = None) -> None:
        self._timeout = timeout
        self._transport = transport

    def parse_csv_bytes(
        self,
        index_code: str,
        raw_bytes: bytes,
        *,
        source_uri: str,
        source_name: str = "niftyindices_official_csv",
        as_of_date: date | None = None,
        allow_dynamic: bool = False,
    ) -> ConstituentFetchResult:
        if not allow_dynamic and index_code not in INDEX_METADATA:
            raise ValueError(f"Unconfigured index code rejected by universe boundary: {index_code}")
        if allow_dynamic and not re.match(r"^[A-Z0-9_]{3,48}$", str(index_code or "")):
            raise ValueError(f"Invalid dynamic index code: {index_code}")
        checksum = sha256_bytes(raw_bytes)
        observed_at = datetime.now(timezone.utc)
        text = raw_bytes.decode("utf-8-sig", errors="replace").strip()
        if not text:
            raise SourceSchemaDriftError(f"Zero-byte constituent CSV for {index_code}")

        reader = csv.DictReader(io.StringIO(text))
        fieldnames = {str(f).strip() for f in (reader.fieldnames or [])}
        if not self.REQUIRED_HEADERS.issubset(fieldnames):
            raise SourceSchemaDriftError(
                f"Schema drift in {index_code} constituent CSV: expected {sorted(self.REQUIRED_HEADERS)}, got {sorted(fieldnames)}"
            )

        rows: list[RawConstituentRow] = []
        rejected = 0
        errors: list[str] = []
        seen_keys: set[tuple[str, str | None]] = set()

        for row_idx, raw_row in enumerate(reader, start=2):
            cleaned = {str(k).strip(): str(v).strip() for k, v in raw_row.items() if k is not None}
            raw_sym = cleaned.get("Symbol", "")
            norm_sym = normalize_symbol(raw_sym)
            comp = cleaned.get("Company Name", "") or raw_sym
            series = (cleaned.get("Series") or "EQ").strip().upper()
            isin = normalize_isin(cleaned.get("ISIN Code"))
            industry = cleaned.get("Industry") or None
            weight = _to_float(cleaned.get("Weightage") or cleaned.get("Weight(%)"))

            if not norm_sym:
                rejected += 1
                errors.append(f"Row {row_idx}: missing symbol")
                continue

            dedup_key = (norm_sym, isin)
            if dedup_key in seen_keys:
                rejected += 1
                errors.append(f"Row {row_idx}: duplicate constituent {norm_sym} within snapshot")
                continue
            seen_keys.add(dedup_key)

            rows.append(
                RawConstituentRow(
                    source_symbol=raw_sym,
                    normalized_symbol=norm_sym,
                    company_name=comp,
                    industry=industry,
                    series=series,
                    isin=isin,
                    weight_pct=weight,
                )
            )

        if not rows:
            raise SourceSchemaDriftError(f"Zero valid constituent rows parsed for {index_code}")

        return ConstituentFetchResult(
            index_code=index_code,
            source_name=source_name,
            source_uri=source_uri,
            as_of_date=as_of_date,
            observed_at=observed_at,
            checksum=checksum,
            parser_version=PARSER_VERSION_CONSTITUENTS,
            file_size_bytes=len(raw_bytes),
            rows=rows,
            rejected_rows=rejected,
            errors=errors,
        )

    def fetch_constituents(
        self,
        index_code: str,
        *,
        csv_url: str | None = None,
        allow_dynamic: bool = False,
    ) -> ConstituentFetchResult:
        catalog = load_index_catalog()
        if csv_url:
            url = str(csv_url).strip()
            allow_dyn = True
        elif index_code in INDEX_METADATA:
            url = str(INDEX_METADATA[index_code]["csv_url"])
            allow_dyn = allow_dynamic
        elif allow_dynamic and index_code in catalog and catalog[index_code].get("csv_url"):
            url = str(catalog[index_code]["csv_url"])
            allow_dyn = True
        else:
            raise ValueError(f"Index {index_code} is outside the configured universe")
        with httpx.Client(timeout=self._timeout, headers=_DEFAULT_HEADERS, follow_redirects=True, transport=self._transport) as client:
            resp = client.get(url)
            if resp.status_code == 429:
                raise SourceRateLimitError(f"Rate limited fetching {index_code} constituents")
            if resp.status_code in (401, 403):
                raise SourceAuthError(f"Access denied ({resp.status_code}) fetching {index_code} constituents")
            resp.raise_for_status()
            return self.parse_csv_bytes(index_code, resp.content, source_uri=url, allow_dynamic=allow_dyn)


# =============================================================================
# 2. Upstox Read-Only Market Data Adapter (V3 Historical + Master + V2 Quotes)
# =============================================================================


class UpstoxMarketDataAdapter:
    """Read-only Upstox adapter with conservative ingestion rate limiter & circuit breaker.

    Strictly preserves headroom for live Market Charts by using a dedicated lower-ceiling
    UpstoxRateLimiter (default 6 req/s, 180 req/min, 750 req/30m vs official 50/500/2000).
    Contains ZERO order placement, modification, or cancellation methods.
    """

    def __init__(
        self,
        access_token: str | None = None,
        *,
        api_base_url: str | None = None,
        instrument_master_url: str | None = None,
        max_per_second: int = 6,
        max_per_minute: int = 180,
        max_per_30_min: int = 750,
        max_retries: int = 3,
        timeout_seconds: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._token = (access_token if access_token is not None else config.UPSTOX_ACCESS_TOKEN).strip()
        self._base_url = (api_base_url or config.UPSTOX_API_BASE_URL).rstrip("/")
        self._master_url = instrument_master_url or config.UPSTOX_INSTRUMENT_MASTER_URL
        self._max_retries = max_retries
        self._timeout = timeout_seconds
        self._transport = transport
        self._limiter = UpstoxRateLimiter(
            max_per_second=max_per_second,
            max_per_minute=max_per_minute,
            max_per_30_min=max_per_30_min,
            max_retries=max_retries,
        )
        self._client = UpstoxClient(
            self._token,
            api_base_url=self._base_url,
            instrument_master_url=self._master_url,
            timeout_seconds=timeout_seconds,
            transport=transport,
            rate_limiter=self._limiter,
        )
        self._auth_broken = False
        self._consecutive_failures = 0
        self._circuit_open_until = 0.0
        self._http_client = httpx.Client(
            timeout=timeout_seconds,
            transport=transport,
            limits=httpx.Limits(max_connections=12, max_keepalive_connections=6),
        )

    @property
    def configured(self) -> bool:
        return bool(self._token) and not self._auth_broken

    @property
    def rate_limiter_stats(self) -> dict[str, Any]:
        return {
            "total_requests": self._limiter._total_requests,
            "total_429_count": self._limiter._total_429_count,
            "cooldown_remaining_s": round(self._limiter.cooldown_remaining, 2),
            "auth_broken": self._auth_broken,
            "circuit_open": time.monotonic() < self._circuit_open_until,
            "ceilings": {
                "per_second": self._limiter.max_per_second,
                "per_minute": self._limiter.max_per_minute,
                "per_30_min": self._limiter.max_per_30_min,
            },
        }

    def _request_json(self, url: str) -> dict[str, Any]:
        if not self._token:
            raise SourceAuthError("UPSTOX_ACCESS_TOKEN is not configured in backend environment.")
        if self._auth_broken:
            raise SourceAuthError("Upstox authentication circuit open due to prior 401/403.")
        if time.monotonic() < self._circuit_open_until:
            raise SourceRateLimitError("Upstox ingestion circuit breaker temporarily open.", retry_after=5.0)

        headers = {"Accept": "application/json", "Authorization": f"Bearer {self._token}"}
        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                self._limiter.acquire(timeout=75.0)
            except RateLimitExceededError as exc:
                raise SourceRateLimitError(str(exc), retry_after=exc.retry_after) from exc
            try:
                resp = self._http_client.get(url, headers=headers)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                self._consecutive_failures += 1
                if attempt < self._max_retries:
                    time.sleep(min(15.0, (1.0 * (2**attempt)) + random.uniform(0.1, 0.5)))
                    continue
                raise RuntimeError(f"Transient transport error after {attempt + 1} attempts: {type(exc).__name__}") from exc

            if resp.status_code in (401, 403):
                self._auth_broken = True
                raise SourceAuthError(f"Upstox authentication failed with HTTP {resp.status_code}.")
            if resp.status_code == 429:
                retry_after = _to_float(resp.headers.get("Retry-After"))
                wait_s = self._limiter.record_429(retry_after)
                if attempt < self._max_retries:
                    time.sleep(min(wait_s, 15.0))
                    continue
                raise SourceRateLimitError("Upstox HTTP 429 rate limit exceeded after retries.", retry_after=wait_s)
            if resp.status_code >= 500:
                self._consecutive_failures += 1
                if self._consecutive_failures >= 8:
                    self._circuit_open_until = time.monotonic() + 30.0
                if attempt < self._max_retries:
                    time.sleep(min(15.0, (1.0 * (2**attempt)) + random.uniform(0.1, 0.5)))
                    continue
                raise RuntimeError(f"Upstox server error HTTP {resp.status_code}")
            if resp.status_code >= 400:
                # Permanent 4xx (invalid key/date/schema) — do NOT retry blindly
                raise ValueError(f"Upstox rejected request with HTTP {resp.status_code}")

            self._consecutive_failures = 0
            try:
                payload = resp.json()
            except Exception as exc:
                raise SourceSchemaDriftError("Upstox returned malformed JSON payload") from exc
            if not isinstance(payload, dict):
                raise SourceSchemaDriftError("Unexpected Upstox JSON root type")
            return payload

        raise RuntimeError(f"Upstox request failed: {last_exc}")

    def get_instrument_master(self, *, force_refresh: bool = False) -> InstrumentMasterSnapshot:
        records = self._client.instrument_master(force_refresh=force_refresh)
        if not records or not isinstance(records, list):
            raise SourceSchemaDriftError("Upstox instrument master returned empty or non-list payload")
        # Validate essential schema keys on a sample
        sample = records[0]
        for req_key in ("instrument_key", "segment", "instrument_type"):
            if req_key not in sample:
                raise SourceSchemaDriftError(f"Upstox master schema drift: missing key '{req_key}'")
        digest = hashlib.sha256(f"{len(records)}:{sample.get('instrument_key')}:{records[-1].get('instrument_key')}".encode()).hexdigest()
        return InstrumentMasterSnapshot(
            provider="upstox",
            source_uri=self._master_url,
            checksum=digest,
            parser_version=PARSER_VERSION_UPSTOX_MASTER,
            observed_at=datetime.now(timezone.utc),
            records=records,
        )

    def get_daily_candles(self, instrument_key: str, start_date: date, end_date: date) -> list[RawDailyBar]:
        """Fetch V3 daily historical candles (never deprecated V2) in bounded chunks."""
        bars, _ = self.get_daily_candles_with_audit(instrument_key, start_date, end_date)
        return bars

    def get_daily_candles_with_audit(
        self,
        instrument_key: str,
        start_date: date,
        end_date: date,
    ) -> tuple[list[RawDailyBar], dict[str, Any]]:
        """Fetch V3 daily historical candles in bounded multi-year chunks and return complete chunk provenance audit."""
        if start_date > end_date:
            return [], {
                "provider": "UPSTOX_V3",
                "instrument_key": instrument_key,
                "requested_start": start_date.isoformat(),
                "requested_end": end_date.isoformat(),
                "chunk_window_days": 1200,
                "chunks": [],
                "total_chunks": 0,
                "total_raw_returned": 0,
                "total_unique_candles": 0,
                "total_duplicates_dropped": 0,
                "earliest_date": None,
                "latest_date": None,
            }
        enc = quote(instrument_key, safe="")
        out_by_date: dict[date, RawDailyBar] = {}
        chunk_logs: list[dict[str, Any]] = []
        total_raw = 0
        total_dupes = 0

        # Upstox V3 allows multi-year daily chunks (up to 1 decade); use 1200-day windows so multi-decade MAX history merges cleanly
        cur_end = end_date
        chunk_idx = 0
        while cur_end >= start_date:
            chunk_idx += 1
            cur_start = max(start_date, cur_end - timedelta(days=1200))
            url = f"{self._base_url}/v3/historical-candle/{enc}/days/1/{cur_end.isoformat()}/{cur_start.isoformat()}"
            payload = self._request_json(url)
            raw_candles = (payload.get("data") or {}).get("candles")
            if raw_candles is None:
                raw_candles = []
            if not isinstance(raw_candles, list):
                raise SourceSchemaDriftError("Upstox V3 daily candles payload is not a list")

            chunk_added = 0
            chunk_dupes = 0
            chunk_dates: list[date] = []
            for row in raw_candles:
                if not isinstance(row, (list, tuple)) or len(row) < 6:
                    continue
                ts_str = str(row[0])
                try:
                    dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                    t_date = dt.astimezone(IST).date() if dt.tzinfo else dt.date()
                except ValueError:
                    continue
                o, h, l, c = _to_decimal(row[1]), _to_decimal(row[2]), _to_decimal(row[3]), _to_decimal(row[4])
                vol = _to_int(row[5])
                if o is None or h is None or l is None or c is None or vol is None:
                    continue
                chunk_dates.append(t_date)
                if t_date in out_by_date:
                    chunk_dupes += 1
                    total_dupes += 1
                    continue
                raw_hash = hashlib.sha256(f"{instrument_key}|{t_date}|{o}|{h}|{l}|{c}|{vol}".encode()).hexdigest()
                out_by_date[t_date] = RawDailyBar(
                    trade_date=t_date,
                    open=o,
                    high=h,
                    low=l,
                    close=c,
                    volume=vol,
                    turnover=(c * Decimal(vol)).quantize(Decimal("0.01")) if vol > 0 else Decimal("0.00"),
                    open_interest=None,
                    adjustment_status="ADJUSTED",
                    source_id="upstox_v3_daily",
                    source_as_of=dt.astimezone(timezone.utc) if dt.tzinfo else datetime.combine(t_date, datetime.min.time(), tzinfo=IST).astimezone(timezone.utc),
                    raw_hash=raw_hash,
                )
                chunk_added += 1

            total_raw += len(raw_candles)
            chunk_logs.append({
                "chunk_index": chunk_idx,
                "request_start": cur_start.isoformat(),
                "request_end": cur_end.isoformat(),
                "raw_returned": len(raw_candles),
                "unique_added": chunk_added,
                "duplicates_dropped": chunk_dupes,
                "earliest_date": min(chunk_dates).isoformat() if chunk_dates else None,
                "latest_date": max(chunk_dates).isoformat() if chunk_dates else None,
            })
            cur_end = cur_start - timedelta(days=1)

        # Upstox V3 serves today's post-close EOD bar via /v3/historical-candle/intraday/{key}/days/1
        # until overnight EOD rollover. Only ingest strictly AFTER NSE 15:35 IST close (never partial live bars!).
        now_ist = datetime.now(IST)
        post_close_today = (now_ist.hour > 15) or (now_ist.hour == 15 and now_ist.minute >= 35)
        if end_date == now_ist.date() and post_close_today and end_date not in out_by_date:
            intra_url = f"{self._base_url}/v3/historical-candle/intraday/{enc}/days/1"
            try:
                intra_payload = self._request_json(intra_url)
                intra_candles = (intra_payload.get("data") or {}).get("candles") or []
                for row in intra_candles:
                    if not isinstance(row, (list, tuple)) or len(row) < 6:
                        continue
                    try:
                        dt = datetime.fromisoformat(str(row[0]).replace("Z", "+00:00"))
                        t_date = dt.astimezone(IST).date() if dt.tzinfo else dt.date()
                    except ValueError:
                        continue
                    if t_date != end_date:
                        continue
                    o, h, l, c = _to_decimal(row[1]), _to_decimal(row[2]), _to_decimal(row[3]), _to_decimal(row[4])
                    vol = _to_int(row[5])
                    if o is None or h is None or l is None or c is None or vol is None or c <= 0:
                        continue
                    raw_hash = hashlib.sha256(f"{instrument_key}|{t_date}|{o}|{h}|{l}|{c}|{vol}".encode()).hexdigest()
                    out_by_date[t_date] = RawDailyBar(
                        trade_date=t_date,
                        open=o,
                        high=h,
                        low=l,
                        close=c,
                        volume=vol,
                        turnover=(c * Decimal(vol)).quantize(Decimal("0.01")) if vol > 0 else Decimal("0.00"),
                        open_interest=None,
                        adjustment_status="ADJUSTED",
                        source_id="upstox_v3_intraday_eod",
                        source_as_of=dt.astimezone(timezone.utc) if dt.tzinfo else datetime.combine(t_date, datetime.min.time(), tzinfo=IST).astimezone(timezone.utc),
                        raw_hash=raw_hash,
                    )
            except Exception:
                # If intraday post-close endpoint is unavailable, fail honestly without fabricating today's bar
                pass

        sorted_bars = [out_by_date[d] for d in sorted(out_by_date.keys())]
        audit = {
            "provider": "UPSTOX_V3",
            "instrument_key": instrument_key,
            "requested_start": start_date.isoformat(),
            "requested_end": end_date.isoformat(),
            "chunk_window_days": 1200,
            "chunks": chunk_logs,
            "total_chunks": len(chunk_logs),
            "total_raw_returned": total_raw,
            "total_unique_candles": len(sorted_bars),
            "total_duplicates_dropped": total_dupes,
            "earliest_date": sorted_bars[0].trade_date.isoformat() if sorted_bars else None,
            "latest_date": sorted_bars[-1].trade_date.isoformat() if sorted_bars else None,
        }
        return sorted_bars, audit

    def get_intraday_candles(self, instrument_key: str, interval: str, start_date: date, end_date: date) -> list[RawIntradayBar]:
        """Fetch V3 intraday candles (15m or 1h) in 25-day bounded chunks."""
        unit_map = {"15m": ("minutes", 15), "1h": ("hours", 1)}
        if interval not in unit_map:
            raise ValueError(f"Unsupported intraday interval for swing engine: {interval}")
        unit, val = unit_map[interval]
        enc = quote(instrument_key, safe="")
        bars: dict[datetime, RawIntradayBar] = {}

        cur_end = end_date
        while cur_end >= start_date:
            cur_start = max(start_date, cur_end - timedelta(days=25))
            url = f"{self._base_url}/v3/historical-candle/{enc}/{unit}/{val}/{cur_end.isoformat()}/{cur_start.isoformat()}"
            payload = self._request_json(url)
            raw_candles = (payload.get("data") or {}).get("candles") or []
            for row in raw_candles:
                if not isinstance(row, (list, tuple)) or len(row) < 6:
                    continue
                try:
                    dt = datetime.fromisoformat(str(row[0]).replace("Z", "+00:00"))
                    dt_utc = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=IST).astimezone(timezone.utc)
                except ValueError:
                    continue
                o, h, l, c = _to_decimal(row[1]), _to_decimal(row[2]), _to_decimal(row[3]), _to_decimal(row[4])
                vol = _to_int(row[5]) or 0
                if o is None or h is None or l is None or c is None:
                    continue
                typical = ((h + l + c) / Decimal(3)).quantize(Decimal("0.0001"))
                bars[dt_utc] = RawIntradayBar(
                    bar_start=dt_utc,
                    interval=interval,
                    open=o,
                    high=h,
                    low=l,
                    close=c,
                    volume=vol,
                    vwap=typical,
                    vwap_source="APPROXIMATE_BAR_VWAP",
                    source_id="upstox_v3_intraday",
                )
            cur_end = cur_start - timedelta(days=1)

        # Compute cumulative session VWAP per trading day (explicitly labelled APPROXIMATE_BAR_VWAP)
        sorted_bars = [bars[t] for t in sorted(bars.keys())]
        by_day: dict[date, list[RawIntradayBar]] = {}
        for b in sorted_bars:
            by_day.setdefault(b.bar_start.astimezone(IST).date(), []).append(b)
        result: list[RawIntradayBar] = []
        for d in sorted(by_day.keys()):
            cum_pv = Decimal("0")
            cum_v = 0
            for b in by_day[d]:
                tp = (b.high + b.low + b.close) / Decimal(3)
                cum_pv += tp * Decimal(b.volume)
                cum_v += b.volume
                sess_vwap = (cum_pv / Decimal(cum_v)).quantize(Decimal("0.0001")) if cum_v > 0 else b.close
                result.append(
                    RawIntradayBar(
                        bar_start=b.bar_start,
                        interval=b.interval,
                        open=b.open,
                        high=b.high,
                        low=b.low,
                        close=b.close,
                        volume=b.volume,
                        vwap=sess_vwap,
                        vwap_source="APPROXIMATE_BAR_VWAP",
                        source_id=b.source_id,
                    )
                )
        return result

    def get_batch_quotes(self, instrument_keys: list[str]) -> dict[str, RawQuoteSnapshot]:
        """Batch Full Market Quote call (max 500 keys per request per Upstox docs)."""
        if not instrument_keys:
            return {}
        out: dict[str, RawQuoteSnapshot] = {}
        now_utc = datetime.now(timezone.utc)
        batch_limit = 450  # Safe headroom below Upstox 500-key ceiling
        for i in range(0, len(instrument_keys), batch_limit):
            chunk = instrument_keys[i : i + batch_limit]
            joined = quote(",".join(chunk), safe=",")
            url = f"{self._base_url}/v2/market-quote/quotes?instrument_key={joined}"
            payload = self._request_json(url)
            data = payload.get("data") or {}
            if not isinstance(data, dict):
                continue
            for _k, q in data.items():
                if not isinstance(q, dict):
                    continue
                ik = str(q.get("instrument_token") or "")
                ltp = _to_float(q.get("last_price"))
                if not ik or ltp is None or ltp <= 0:
                    continue
                depth = q.get("depth") or {}
                buy_book = depth.get("buy") or []
                sell_book = depth.get("sell") or []
                best_bid = _to_float(buy_book[0].get("price")) if buy_book and isinstance(buy_book[0], dict) else None
                best_ask = _to_float(sell_book[0].get("price")) if sell_book and isinstance(sell_book[0], dict) else None
                spread_pct: float | None = None
                if best_bid and best_ask and best_bid > 0 and best_ask >= best_bid:
                    mid = (best_bid + best_ask) / 2.0
                    spread_pct = round(((best_ask - best_bid) / mid) * 100.0, 4)
                out[ik] = RawQuoteSnapshot(
                    instrument_key=ik,
                    last_price=ltp,
                    bid_price=best_bid,
                    ask_price=best_ask,
                    spread_pct=spread_pct,
                    volume=_to_int(q.get("volume")) or 0,
                    as_of=now_utc,
                )
        return out

    def check_readiness(self) -> dict[str, Any]:
        """Verify provider credentials, master readability, key resolution & bounded V3 test."""
        report: dict[str, Any] = {
            "provider": "upstox",
            "credentials_configured": bool(self._token),
            "auth_ok": False,
            "master_readable": False,
            "sample_index_resolved": None,
            "v3_daily_candle_ok": False,
            "schema_version": PARSER_VERSION_UPSTOX_V3,
            "rate_limits": self.rate_limiter_stats,
            "error": None,
        }
        if not self._token:
            report["error"] = "UPSTOX_ACCESS_TOKEN not configured"
            return report
        try:
            master = self.get_instrument_master()
            report["master_readable"] = len(master.records) > 0
            n50_key = None
            for r in master.records:
                if r.get("segment") == "NSE_INDEX" and str(r.get("name", "")).strip().upper() == "NIFTY 50":
                    n50_key = r.get("instrument_key")
                    break
            report["sample_index_resolved"] = n50_key
            if n50_key:
                end_d = default_calendar.get_latest_completed_trading_day()
                start_d = end_d - timedelta(days=10)
                bars = self.get_daily_candles(n50_key, start_d, end_d)
                report["auth_ok"] = True
                report["v3_daily_candle_ok"] = len(bars) > 0
                report["latest_bar_date"] = bars[-1].trade_date.isoformat() if bars else None
        except Exception as exc:
            report["error"] = f"{type(exc).__name__}: {exc}"
        return report


# =============================================================================
# 3. Official NSE Security-Wise Delivery Adapter (sec_bhavdata_full + MTO)
# =============================================================================


class NseDeliveryAdapter:
    """Fetches and validates official NSE security-wise delivery reports.

    Never infers delivery percentage from Upstox candle volume.
    Primary: https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{DDMMYYYY}.csv
    Fallback: https://nsearchives.nseindia.com/archives/equities/mto/MTO_{DDMMYYYY}.DAT
    """

    def __init__(self, *, timeout: float = 12.0, transport: httpx.BaseTransport | None = None) -> None:
        self._timeout = timeout
        self._transport = transport

    def parse_sec_bhavdata_bytes(
        self,
        raw_bytes: bytes,
        trade_date: date,
        *,
        source_uri: str,
    ) -> tuple[list[RawDeliveryRow], dict[str, Any]]:
        checksum = sha256_bytes(raw_bytes)
        text = raw_bytes.decode("utf-8-sig", errors="replace").strip()
        if len(raw_bytes) < 80 or not text:
            raise SourceNotPublishedError(f"NSE sec_bhavdata_full for {trade_date} is empty or not yet published ({len(raw_bytes)} bytes)")

        reader = csv.DictReader(io.StringIO(text))
        headers = {str(h).strip().upper() for h in (reader.fieldnames or [])}
        required = {"SYMBOL", "SERIES", "TTL_TRD_QNTY", "DELIV_QTY"}
        if not required.issubset(headers):
            raise SourceSchemaDriftError(f"Malformed NSE sec_bhavdata_full headers: {sorted(headers)}")

        rows: list[RawDeliveryRow] = []
        invalid_count = 0
        for raw_row in reader:
            cleaned = {str(k).strip().upper(): str(v).strip() for k, v in raw_row.items() if k is not None}
            sym = normalize_symbol(cleaned.get("SYMBOL"))
            series = (cleaned.get("SERIES") or "").strip().upper()
            if not sym or series not in {"EQ", "BE", "BZ", "SM", "ST"}:
                continue
            trd_qty = _to_int(cleaned.get("TTL_TRD_QNTY"))
            deliv_qty = _to_int(cleaned.get("DELIV_QTY"))
            pub_pct = _to_float(cleaned.get("DELIV_PER"))
            turnover_lacs = _to_decimal(cleaned.get("TURNOVER_LACS"))
            traded_val = (turnover_lacs * Decimal("100000")).quantize(Decimal("0.01")) if turnover_lacs is not None else None
            vwap = _to_decimal(cleaned.get("AVG_PRICE"))
            no_trades = _to_int(cleaned.get("NO_OF_TRADES"))

            if trd_qty is None or deliv_qty is None or trd_qty < 0 or deliv_qty < 0:
                invalid_count += 1
                continue
            calc_pct = round((deliv_qty / trd_qty) * 100.0, 2) if trd_qty > 0 else None
            rh = hashlib.sha256(f"{sym}|{series}|{trade_date}|{trd_qty}|{deliv_qty}|{pub_pct}".encode()).hexdigest()
            rows.append(
                RawDeliveryRow(
                    symbol=sym,
                    series=series,
                    trade_date=trade_date,
                    total_traded_quantity=trd_qty,
                    deliverable_quantity=deliv_qty,
                    published_delivery_pct=pub_pct,
                    calculated_delivery_pct=calc_pct,
                    traded_value=traded_val,
                    vwap=vwap,
                    number_of_trades=no_trades,
                    source_id="nse_sec_bhavdata_full",
                    raw_hash=rh,
                )
            )

        meta = {
            "source_name": "nse_sec_bhavdata_full",
            "source_uri": source_uri,
            "checksum": checksum,
            "parser_version": PARSER_VERSION_NSE_DELIVERY,
            "file_size_bytes": len(raw_bytes),
            "row_count_received": len(rows) + invalid_count,
            "row_count_accepted": len(rows),
            "invalid_rows": invalid_count,
        }
        return rows, meta

    def parse_mto_bytes(
        self,
        raw_bytes: bytes,
        trade_date: date,
        *,
        source_uri: str,
    ) -> tuple[list[RawDeliveryRow], dict[str, Any]]:
        checksum = sha256_bytes(raw_bytes)
        text = raw_bytes.decode("utf-8-sig", errors="replace").strip()
        if len(raw_bytes) < 80 or "MTO" not in text[:200]:
            raise SourceNotPublishedError(f"NSE MTO report for {trade_date} not published or malformed")
        rows: list[RawDeliveryRow] = []
        for line in text.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 7 or parts[0] != "20":
                continue
            sym = normalize_symbol(parts[2])
            series = parts[3].upper()
            trd_qty = _to_int(parts[4])
            deliv_qty = _to_int(parts[5])
            pub_pct = _to_float(parts[6])
            if not sym or trd_qty is None or deliv_qty is None or trd_qty < 0 or deliv_qty < 0:
                continue
            calc_pct = round((deliv_qty / trd_qty) * 100.0, 2) if trd_qty > 0 else None
            rh = hashlib.sha256(f"{sym}|{series}|{trade_date}|{trd_qty}|{deliv_qty}|{pub_pct}".encode()).hexdigest()
            rows.append(
                RawDeliveryRow(
                    symbol=sym,
                    series=series,
                    trade_date=trade_date,
                    total_traded_quantity=trd_qty,
                    deliverable_quantity=deliv_qty,
                    published_delivery_pct=pub_pct,
                    calculated_delivery_pct=calc_pct,
                    source_id="nse_mto_dat",
                    raw_hash=rh,
                )
            )
        meta = {
            "source_name": "nse_mto_dat",
            "source_uri": source_uri,
            "checksum": checksum,
            "parser_version": PARSER_VERSION_NSE_MTO,
            "file_size_bytes": len(raw_bytes),
            "row_count_received": len(rows),
            "row_count_accepted": len(rows),
        }
        return rows, meta

    def fetch_delivery_report(self, trade_date: date) -> tuple[list[RawDeliveryRow], dict[str, Any]]:
        ddmmyyyy = trade_date.strftime("%d%m%Y")
        primary_url = f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{ddmmyyyy}.csv"
        fallback_url = f"https://nsearchives.nseindia.com/archives/equities/mto/MTO_{ddmmyyyy}.DAT"

        with httpx.Client(timeout=self._timeout, headers=_DEFAULT_HEADERS, follow_redirects=True, transport=self._transport) as client:
            resp = client.get(primary_url)
            if resp.status_code == 200 and len(resp.content) > 100:
                return self.parse_sec_bhavdata_bytes(resp.content, trade_date, source_uri=primary_url)
            resp2 = client.get(fallback_url)
            if resp2.status_code == 200 and len(resp2.content) > 100:
                return self.parse_mto_bytes(resp2.content, trade_date, source_uri=fallback_url)
            raise SourceNotPublishedError(
                f"Official NSE delivery file not available for {trade_date} (primary HTTP {resp.status_code}, fallback HTTP {resp2.status_code})"
            )

    def parse_sec_bhavdata_ohlcv_bytes(
        self,
        raw_bytes: bytes,
        trade_date: date,
        *,
        source_uri: str,
    ) -> tuple[dict[str, RawDailyBar], dict[str, Any]]:
        """Parse official NSE sec_bhavdata_full CSV into verified OHLCV RawDailyBar records for audit recovery."""
        checksum = sha256_bytes(raw_bytes)
        text = raw_bytes.decode("utf-8-sig", errors="replace").strip()
        if len(raw_bytes) < 80 or not text:
            raise SourceNotPublishedError(f"NSE sec_bhavdata_full for {trade_date} is empty")
        reader = csv.DictReader(io.StringIO(text))
        headers = {str(h).strip().upper() for h in (reader.fieldnames or [])}
        required = {"SYMBOL", "SERIES", "OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE", "TTL_TRD_QNTY"}
        if not required.issubset(headers):
            raise SourceSchemaDriftError(f"Malformed NSE sec_bhavdata_full OHLCV headers: {sorted(headers)}")
        out: dict[str, RawDailyBar] = {}
        for raw_row in reader:
            cleaned = {str(k).strip().upper(): str(v).strip() for k, v in raw_row.items() if k is not None}
            sym = normalize_symbol(cleaned.get("SYMBOL"))
            series = (cleaned.get("SERIES") or "").strip().upper()
            if not sym or series not in {"EQ", "BE", "BZ"}:
                continue
            o = _to_decimal(cleaned.get("OPEN_PRICE"))
            h = _to_decimal(cleaned.get("HIGH_PRICE"))
            l = _to_decimal(cleaned.get("LOW_PRICE"))
            c = _to_decimal(cleaned.get("CLOSE_PRICE"))
            vol = _to_int(cleaned.get("TTL_TRD_QNTY"))
            turnover_lacs = _to_decimal(cleaned.get("TURNOVER_LACS"))
            if o is None or h is None or l is None or c is None or vol is None or vol < 0 or c <= 0:
                continue
            turnover = (turnover_lacs * Decimal("100000")).quantize(Decimal("0.01")) if turnover_lacs is not None else (c * Decimal(vol)).quantize(Decimal("0.01"))
            rh = hashlib.sha256(f"nse_bhav|{sym}|{trade_date}|{o}|{h}|{l}|{c}|{vol}|{checksum[:16]}".encode()).hexdigest()
            out[sym] = RawDailyBar(
                trade_date=trade_date,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=vol,
                turnover=turnover,
                open_interest=None,
                adjustment_status="UNADJUSTED",
                source_id="nse_sec_bhavdata_full_recovery",
                source_as_of=datetime.combine(trade_date, datetime.min.time(), tzinfo=IST).astimezone(timezone.utc),
                raw_hash=rh,
            )
        meta = {
            "source_name": "nse_sec_bhavdata_full",
            "source_uri": source_uri,
            "checksum": checksum,
            "parser_version": PARSER_VERSION_NSE_DELIVERY,
            "row_count_accepted": len(out),
        }
        return out, meta

    def fetch_bhavdata_ohlcv(self, trade_date: date) -> tuple[dict[str, RawDailyBar], dict[str, Any]]:
        """Download official NSE sec_bhavdata_full CSV and extract verified OHLCV bars (64-bit volume safe)."""
        ddmmyyyy = trade_date.strftime("%d%m%Y")
        url = f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{ddmmyyyy}.csv"
        with httpx.Client(timeout=self._timeout, headers=_DEFAULT_HEADERS, follow_redirects=True, transport=self._transport) as client:
            resp = client.get(url)
            if resp.status_code == 200 and len(resp.content) > 100:
                return self.parse_sec_bhavdata_ohlcv_bytes(resp.content, trade_date, source_uri=url)
            raise SourceNotPublishedError(f"Official NSE Bhavdata OHLCV not available for {trade_date} (HTTP {resp.status_code})")


# =============================================================================
# 4. Official NSE Auxiliary Feeds (Surveillance, F&O Ban, F&O UDiFF, Deals)
# =============================================================================


class NseAuxiliaryFeedsAdapter:
    """Official NSE archives for surveillance/price-bands, F&O ban, F&O OI/basis, and bulk/block deals."""

    def __init__(self, *, timeout: float = 12.0, transport: httpx.BaseTransport | None = None) -> None:
        self._timeout = timeout
        self._transport = transport

    def fetch_surveillance_price_bands(self) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
        url = "https://nsearchives.nseindia.com/content/equities/sec_list.csv"
        with httpx.Client(timeout=self._timeout, headers=_DEFAULT_HEADERS, follow_redirects=True, transport=self._transport) as client:
            resp = client.get(url)
            resp.raise_for_status()
            checksum = sha256_bytes(resp.content)
            text = resp.content.decode("utf-8-sig", errors="replace").strip()
            reader = csv.DictReader(io.StringIO(text))
            out: dict[str, dict[str, Any]] = {}
            for raw in reader:
                c = {str(k).strip().lower(): str(v).strip() for k, v in raw.items() if k is not None}
                sym = normalize_symbol(c.get("symbol"))
                if not sym:
                    continue
                series = (c.get("series") or "EQ").upper()
                band = _to_float(c.get("band"))
                remarks = c.get("remarks") or ""
                rem_u = remarks.upper()
                asm_stage = None
                if "ASM" in rem_u:
                    m = re.search(r"(LT|ST)?\s*ASM\s*(STAGE\s*)?(I+|IV|[1-4])", rem_u)
                    asm_stage = m.group(0) if m else "ASM"
                gsm_stage = None
                if "GSM" in rem_u:
                    m = re.search(r"GSM\s*(STAGE\s*)?(I+|IV|[1-4])", rem_u)
                    gsm_stage = m.group(0) if m else "GSM"
                out[sym] = {
                    "symbol": sym,
                    "series": series,
                    "band_pct": band,
                    "asm_stage": asm_stage,
                    "gsm_stage": gsm_stage,
                    "esm_flag": "ESM" in rem_u,
                    "trade_to_trade": series in {"BE", "BZ", "T2T"} or "T2T" in rem_u or "TRADE FOR TRADE" in rem_u,
                    "periodic_call_auction": "CALL AUCTION" in rem_u or "PCA" in rem_u,
                    "suspended": "SUSPEND" in rem_u,
                    "remarks": remarks if remarks != "-" else None,
                    "source_id": "nse_sec_list_csv",
                }
            return out, {
                "source_name": "nse_sec_list_csv",
                "source_uri": url,
                "checksum": checksum,
                "row_count": len(out),
                "parser_version": PARSER_VERSION_NSE_AUX,
            }

    def fetch_fo_ban_list(self) -> tuple[set[str], dict[str, Any]]:
        url = "https://nsearchives.nseindia.com/content/fo/fo_secban.csv"
        with httpx.Client(timeout=self._timeout, headers=_DEFAULT_HEADERS, follow_redirects=True, transport=self._transport) as client:
            resp = client.get(url)
            resp.raise_for_status()
            checksum = sha256_bytes(resp.content)
            text = resp.content.decode("utf-8-sig", errors="replace").strip()
            banned: set[str] = set()
            for line in text.splitlines()[1:]:
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 2 and parts[1]:
                    banned.add(normalize_symbol(parts[1]))
            return banned, {
                "source_name": "nse_fo_secban_csv",
                "source_uri": url,
                "checksum": checksum,
                "ban_count": len(banned),
            }

    def fetch_fo_udiff_derivatives(self, trade_date: date, allowed_symbols: set[str]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
        """Parse official NSE UDiFF F&O BhavCopy zip for near-month stock futures OI/basis & option OI."""
        yyyymmdd = trade_date.strftime("%Y%m%d")
        url = f"https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{yyyymmdd}_F_0000.csv.zip"
        with httpx.Client(timeout=max(self._timeout, 20.0), headers=_DEFAULT_HEADERS, follow_redirects=True, transport=self._transport) as client:
            resp = client.get(url)
            if resp.status_code != 200 or len(resp.content) < 500:
                raise SourceNotPublishedError(f"NSE F&O UDiFF BhavCopy not available for {trade_date} (HTTP {resp.status_code})")
            checksum = sha256_bytes(resp.content)
            zf = zipfile.ZipFile(io.BytesIO(resp.content))
            csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
            if not csv_names:
                raise SourceSchemaDriftError("NSE F&O UDiFF zip missing CSV member")
            raw_csv = zf.read(csv_names[0]).decode("utf-8-sig", errors="replace")
            reader = csv.DictReader(io.StringIO(raw_csv))

            # Collect nearest-expiry stock futures (STF) and aggregate option OI (STO)
            fut_by_sym: dict[str, dict[str, Any]] = {}
            opt_ce_oi: dict[str, list[tuple[float, int]]] = {}
            opt_pe_oi: dict[str, list[tuple[float, int]]] = {}

            for row in reader:
                inst = str(row.get("FinInstrmTp") or "").strip().upper()
                sym = normalize_symbol(row.get("TckrSymb"))
                if not sym or (allowed_symbols and sym not in allowed_symbols):
                    continue
                exp_s = str(row.get("XpryDt") or "").strip()[:10]
                oi = _to_int(row.get("OpnIntrst")) or 0
                chg_oi = _to_int(row.get("ChngInOpnIntrst")) or 0
                if inst == "STF":
                    fut_close = _to_decimal(row.get("ClsPric"))
                    und_close = _to_decimal(row.get("UndrlygPric"))
                    if fut_close is None:
                        continue
                    prev = fut_by_sym.get(sym)
                    # Choose nearest expiry for basis, sum total OI across expiries
                    if prev is None or (exp_s and exp_s < prev["nearest_expiry"]):
                        basis = None
                        if und_close and und_close > 0:
                            basis = round(float((fut_close - und_close) / und_close * Decimal(100)), 4)
                        fut_by_sym[sym] = {
                            "nearest_expiry": exp_s,
                            "futures_close": fut_close,
                            "spot_close": und_close,
                            "futures_oi": (prev["futures_oi"] if prev else 0) + oi,
                            "oi_change": (prev["oi_change"] if prev else 0) + chg_oi,
                            "futures_basis_pct": basis,
                            "fno_applicable": True,
                            "source_id": "nse_fo_udiff_bhavcopy",
                        }
                    else:
                        prev["futures_oi"] += oi
                        prev["oi_change"] += chg_oi
                elif inst == "STO" and oi > 0:
                    opt_tp = str(row.get("OptnTp") or "").strip().upper()
                    strike = _to_float(row.get("StrkPric"))
                    if strike is None:
                        continue
                    if opt_tp == "CE":
                        opt_ce_oi.setdefault(sym, []).append((strike, oi))
                    elif opt_tp == "PE":
                        opt_pe_oi.setdefault(sym, []).append((strike, oi))

            for sym, fdata in fut_by_sym.items():
                top_ce = sorted(opt_ce_oi.get(sym, []), key=lambda x: x[1], reverse=True)[:3]
                top_pe = sorted(opt_pe_oi.get(sym, []), key=lambda x: x[1], reverse=True)[:3]
                fdata["option_oi"] = {
                    "top_call_oi_strikes": [{"strike": s, "oi": o} for s, o in top_ce],
                    "top_put_oi_strikes": [{"strike": s, "oi": o} for s, o in top_pe],
                }
            return fut_by_sym, {
                "source_name": "nse_fo_udiff_bhavcopy",
                "source_uri": url,
                "checksum": checksum,
                "symbols_covered": len(fut_by_sym),
            }

    def fetch_bulk_block_deals(self, allowed_symbols: set[str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        deals: list[dict[str, Any]] = []
        meta_files: list[dict[str, Any]] = []
        with httpx.Client(timeout=self._timeout, headers=_DEFAULT_HEADERS, follow_redirects=True, transport=self._transport) as client:
            for deal_type, url in (
                ("BULK", "https://nsearchives.nseindia.com/content/equities/bulk.csv"),
                ("BLOCK", "https://nsearchives.nseindia.com/content/equities/block.csv"),
            ):
                try:
                    resp = client.get(url)
                    if resp.status_code != 200 or len(resp.content) < 40:
                        continue
                    checksum = sha256_bytes(resp.content)
                    text = resp.content.decode("utf-8-sig", errors="replace").strip()
                    reader = csv.DictReader(io.StringIO(text))
                    cnt = 0
                    for row in reader:
                        c = {str(k).strip().lower(): str(v).strip() for k, v in row.items() if k is not None}
                        sym = normalize_symbol(c.get("symbol"))
                        if not sym or (allowed_symbols and sym not in allowed_symbols):
                            continue
                        raw_d = c.get("date", "")
                        try:
                            td = datetime.strptime(raw_d, "%d-%b-%Y").date()
                        except ValueError:
                            continue
                        qty = _to_int(c.get("quantity traded")) or 0
                        price = _to_decimal(c.get("trade price / wght. avg. price"))
                        if qty <= 0 or price is None:
                            continue
                        side = (c.get("buy/sell") or "BUY").upper()
                        client_name = c.get("client name") or "Unknown"
                        deals.append({
                            "symbol": sym,
                            "trade_date": td,
                            "buyer": client_name if side == "BUY" else None,
                            "seller": client_name if side == "SELL" else None,
                            "side": side,
                            "quantity": qty,
                            "price": price,
                            "deal_type": deal_type,
                            "source_id": f"nse_{deal_type.lower()}_csv",
                        })
                        cnt += 1
                    meta_files.append({"deal_type": deal_type, "url": url, "checksum": checksum, "matched_rows": cnt})
                except Exception as exc:
                    meta_files.append({"deal_type": deal_type, "url": url, "error": str(exc)})
        return deals, {"files": meta_files, "total_matched_deals": len(deals)}


# =============================================================================
# 5. Deterministic Synthetic Fixture Provider (STRICTLY FOR TESTS ONLY)
# =============================================================================


class SyntheticFixtureProvider:
    """Explicitly labelled synthetic data generator for unit, integration, and 600-stock scale tests.

    NEVER used silently in production runs. All emitted records carry `source_id='SYNTHETIC_FIXTURE'`.
    """

    def __init__(self, num_stocks: int = 30, sessions: int = 250, end_date: date = date(2026, 11, 27)) -> None:
        self.num_stocks = num_stocks
        self.sessions = sessions
        self.end_date = end_date
        self.trading_days = default_calendar.get_last_n_trading_days(end_date, sessions)
        self._build_fixtures()

    def _build_fixtures(self) -> None:
        industries = [
            "Financial Services", "Information Technology", "Automobile and Auto Components",
            "Healthcare", "Metals & Mining", "Capital Goods", "Fast Moving Consumer Goods", "Oil Gas & Consumable Fuels",
        ]
        self.stocks: list[dict[str, Any]] = []
        for i in range(self.num_stocks):
            sym = f"SYNTH{i + 1:03d}"
            isin = f"INE999S{i + 1:05d}"
            ind = industries[i % len(industries)]
            self.stocks.append({
                "symbol": sym,
                "isin": isin,
                "company_name": f"Synthetic Test Corp {i + 1}",
                "industry": ind,
                "series": "EQ",
                "instrument_key": f"NSE_EQ|{isin}",
                "profile": "BREAKOUT_WINNER" if i < max(3, self.num_stocks // 10) else (
                    "PRE_BREAKOUT" if i < max(6, self.num_stocks // 5) else (
                        "WEAK_UNDERPERFORMER" if i % 3 == 0 else "LOW_VOLUME_BREAKOUT"
                    )
                ),
            })

        # Assign across the 10 indices with deliberate multi-index overlaps!
        self.index_members: dict[str, list[dict[str, Any]]] = {code: [] for code in ALLOWED_INDICES}
        for idx_i, st in enumerate(self.stocks):
            # Broad indices
            if idx_i % 4 == 0:
                self.index_members["NIFTY_50"].append(st)
            elif idx_i % 4 == 1:
                self.index_members["NIFTY_NEXT_50"].append(st)
            elif idx_i % 4 == 2:
                self.index_members["NIFTY_MIDCAP_150"].append(st)
            else:
                self.index_members["NIFTY_SMALLCAP_250"].append(st)
            # Sector overlaps
            ind = st["industry"]
            if ind == "Financial Services":
                self.index_members["NIFTY_FINANCIAL_SERVICES"].append(st)
                if idx_i % 2 == 0:
                    self.index_members["NIFTY_BANK"].append(st)
            elif ind == "Information Technology":
                self.index_members["NIFTY_IT"].append(st)
            elif ind == "Automobile and Auto Components":
                self.index_members["NIFTY_AUTO"].append(st)
            elif ind == "Healthcare":
                self.index_members["NIFTY_PHARMA"].append(st)
            elif ind == "Metals & Mining":
                self.index_members["NIFTY_METAL"].append(st)

        # Ensure every one of the 10 indices has at least 3 members even for small num_stocks
        for code in ALLOWED_INDICES:
            if len(self.index_members[code]) < 3:
                for st in self.stocks[:3]:
                    if st not in self.index_members[code]:
                        self.index_members[code].append(st)

    def fetch_constituents(self, index_code: str) -> ConstituentFetchResult:
        members = self.index_members[index_code]
        rows = [
            RawConstituentRow(
                source_symbol=m["symbol"],
                normalized_symbol=m["symbol"],
                company_name=m["company_name"],
                industry=m["industry"],
                series="EQ",
                isin=m["isin"],
            )
            for m in members
        ]
        raw_repr = f"SYNTHETIC_FIXTURE:{index_code}:{len(rows)}:{self.end_date}".encode()
        return ConstituentFetchResult(
            index_code=index_code,
            source_name="SYNTHETIC_FIXTURE",
            source_uri=f"fixture://niftyindices/{index_code}",
            as_of_date=self.end_date,
            observed_at=datetime.now(timezone.utc),
            checksum=sha256_bytes(raw_repr),
            parser_version="synthetic_fixture_v1",
            file_size_bytes=len(raw_repr),
            rows=rows,
        )

    def get_instrument_master(self, *, force_refresh: bool = False) -> InstrumentMasterSnapshot:
        recs: list[dict[str, Any]] = []
        for code, meta in INDEX_METADATA.items():
            recs.append({
                "segment": "NSE_INDEX",
                "instrument_type": "INDEX",
                "instrument_key": f"NSE_INDEX|{meta['display_name']}",
                "name": meta["display_name"],
                "trading_symbol": code,
            })
        for st in self.stocks:
            recs.append({
                "segment": "NSE_EQ",
                "instrument_type": "EQ",
                "instrument_key": st["instrument_key"],
                "trading_symbol": st["symbol"],
                "name": st["company_name"],
                "isin": st["isin"],
                "tick_size": 0.05,
                "lot_size": 1,
                "exchange_token": str(10000 + abs(hash(st["symbol"])) % 80000),
            })
        return InstrumentMasterSnapshot(
            provider="SYNTHETIC_FIXTURE",
            source_uri="fixture://upstox/master",
            checksum=sha256_bytes(f"SYNTHETIC_MASTER:{len(recs)}".encode()),
            parser_version="synthetic_fixture_v1",
            observed_at=datetime.now(timezone.utc),
            records=recs,
        )

    def get_daily_candles(self, instrument_key: str, start_date: date, end_date: date) -> list[RawDailyBar]:
        is_index = instrument_key.startswith("NSE_INDEX|")
        seed = sum(ord(ch) for ch in instrument_key)
        rng = random.Random(seed)
        profile = "INDEX_UP"
        if not is_index:
            found = next((s for s in self.stocks if s["instrument_key"] == instrument_key), None)
            profile = found["profile"] if found else "WEAK_UNDERPERFORMER"

        base = 24000.0 if is_index else (500.0 + (seed % 1500))
        bars: list[RawDailyBar] = []
        price = base
        n = len(self.trading_days)
        for i, d in enumerate(self.trading_days):
            if d < start_date or d > end_date:
                continue
            if is_index:
                drift = 0.0008 if "IT" in instrument_key or "BANK" in instrument_key or "50" in instrument_key else 0.0004
                if i >= n - 10:
                    drift = 0.0035 if ("IT" in instrument_key or "BANK" in instrument_key or "PHARMA" in instrument_key) else 0.0018
                ret = drift + rng.uniform(-0.003, 0.003)
                vol = 0
            elif profile == "BREAKOUT_WINNER":
                # Constructive uptrend, flat 18-day base, then explosive breakout on last day!
                if i < n - 20:
                    ret = 0.0012 + rng.uniform(-0.004, 0.004)
                    vol = int(400_000 + rng.uniform(-40_000, 40_000))
                elif i < n - 1:
                    # Clean higher-low consolidation near highs
                    ret = 0.0003 if i >= n - 5 else rng.uniform(-0.0025, 0.0025)
                    vol = int(380_000 + rng.uniform(-30_000, 30_000))
                else:
                    # Confirmed daily breakout above 50D/52W high with 2.4x volume
                    ret = 0.024
                    vol = int(980_000)
            elif profile == "PRE_BREAKOUT":
                ret = 0.0011 if i < n - 1 else 0.004
                vol = int(350_000 + rng.uniform(-30_000, 30_000))
            elif profile == "LOW_VOLUME_BREAKOUT":
                ret = 0.001 if i < n - 1 else 0.018
                vol = int(350_000 if i < n - 1 else 280_000)  # < 1.0x volume -> must reject SETUP-007!
            else:
                ret = -0.0015 + rng.uniform(-0.005, 0.003)
                vol = int(300_000 + rng.uniform(-30_000, 30_000))

            prev_c = price
            close = max(10.0, round(prev_c * (1.0 + ret), 2))
            open_p = round(prev_c * (1.0 + ret * 0.25), 2)
            high_p = round(max(open_p, close) * (1.003 if i == n - 1 and profile == "BREAKOUT_WINNER" else 1.008), 2)
            low_p = round(min(open_p, close) * 0.994, 2)
            price = close
            o_d, h_d, l_d, c_d = _to_decimal(open_p), _to_decimal(high_p), _to_decimal(low_p), _to_decimal(close)
            assert o_d and h_d and l_d and c_d
            bars.append(
                RawDailyBar(
                    trade_date=d,
                    open=o_d,
                    high=h_d,
                    low=l_d,
                    close=c_d,
                    volume=vol,
                    turnover=(c_d * Decimal(vol)).quantize(Decimal("0.01")),
                    adjustment_status="ADJUSTED",
                    source_id="SYNTHETIC_FIXTURE",
                    source_as_of=datetime.combine(d, datetime.min.time(), tzinfo=IST).astimezone(timezone.utc),
                    raw_hash=hashlib.sha256(f"SYNTH|{instrument_key}|{d}|{c_d}".encode()).hexdigest(),
                )
            )
        return bars

    def get_intraday_candles(self, instrument_key: str, interval: str, start_date: date, end_date: date) -> list[RawIntradayBar]:
        return []

    def get_batch_quotes(self, instrument_keys: list[str]) -> dict[str, RawQuoteSnapshot]:
        return {}

    def fetch_delivery_report(self, trade_date: date) -> tuple[list[RawDeliveryRow], dict[str, Any]]:
        rows: list[RawDeliveryRow] = []
        is_last = trade_date == self.end_date
        for st in self.stocks:
            base_deliv = 45.0
            pct = 62.0 if (is_last and st["profile"] == "BREAKOUT_WINNER") else (38.0 if is_last and st["profile"] == "WEAK_UNDERPERFORMER" else base_deliv)
            trd_qty = 980_000 if (is_last and st["profile"] == "BREAKOUT_WINNER") else 400_000
            deliv_qty = int(trd_qty * (pct / 100.0))
            rows.append(
                RawDeliveryRow(
                    symbol=st["symbol"],
                    series="EQ",
                    trade_date=trade_date,
                    total_traded_quantity=trd_qty,
                    deliverable_quantity=deliv_qty,
                    published_delivery_pct=round(pct, 2),
                    calculated_delivery_pct=round((deliv_qty / trd_qty) * 100.0, 2),
                    source_id="SYNTHETIC_FIXTURE",
                    raw_hash=hashlib.sha256(f"SYNTH_DELIV|{st['symbol']}|{trade_date}|{deliv_qty}".encode()).hexdigest(),
                )
            )
        return rows, {
            "source_name": "SYNTHETIC_FIXTURE",
            "source_uri": f"fixture://nse/delivery/{trade_date}",
            "checksum": sha256_bytes(f"SYNTH_DELIV:{trade_date}:{len(rows)}".encode()),
            "parser_version": "synthetic_fixture_v1",
            "file_size_bytes": len(rows) * 64,
            "row_count_received": len(rows),
            "row_count_accepted": len(rows),
        }

    def check_readiness(self) -> dict[str, Any]:
        return {"provider": "SYNTHETIC_FIXTURE", "credentials_configured": True, "auth_ok": True, "master_readable": True, "v3_daily_candle_ok": True}
