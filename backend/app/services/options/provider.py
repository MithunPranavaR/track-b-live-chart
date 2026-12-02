"""Upstox Options Lab Provider Adapter.

Integrates all official Upstox Options APIs while reusing Market Lab's shared
rate limiter, token configuration, and PostgreSQL caching layer:
1. GET /v2/option/contract
2. GET /v2/option/chain
3. GET /v2/expired-instruments/expiries (Upstox Plus)
4. GET /v2/expired-instruments/option/contract (Upstox Plus)
5. GET /v2/expired-instruments/historical-candle/{expired_instrument_key}/{interval}/{to_date}/{from_date} (Upstox Plus)
6. GET /v3/historical-candle/{instrument_key}/{unit}/{interval}/{to_date}/{from_date} (Active Option Contracts)
7. GET /v2/charges/brokerage
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx

from app import config
from app.providers.rate_limiter import (
    RateLimitExceededError,
    UpstoxRateLimiter,
    default_rate_limiter,
)
from app.services.options.greeks import normalize_live_provider_greeks
from app.storage.database import (
    get_cached_option_candles,
    get_cached_option_contracts,
    get_cached_option_expiries,
    save_option_data_job,
    upsert_option_candles,
    upsert_option_contracts,
)

logger = logging.getLogger("market_lab.options.provider")
IST = ZoneInfo("Asia/Kolkata")

SUPPORTED_UNDERLYINGS: list[dict[str, Any]] = [
    {
        "underlying_key": "NSE_INDEX|Nifty 50",
        "symbol": "NIFTY 50",
        "underlying_symbol": "NIFTY",
        "exchange": "NSE",
        "segment": "NSE_INDEX",
        "strike_step": 50.0,
        "default_lot_size": 65,
    },
    {
        "underlying_key": "NSE_INDEX|Nifty Bank",
        "symbol": "NIFTY BANK",
        "underlying_symbol": "BANKNIFTY",
        "exchange": "NSE",
        "segment": "NSE_INDEX",
        "strike_step": 100.0,
        "default_lot_size": 30,
    },
    {
        "underlying_key": "NSE_INDEX|Nifty Fin Service",
        "symbol": "FINNIFTY",
        "underlying_symbol": "FINNIFTY",
        "exchange": "NSE",
        "segment": "NSE_INDEX",
        "strike_step": 50.0,
        "default_lot_size": 65,
    },
]

_EXPIRED_INTERVAL_MAP: dict[str, str] = {
    "1m": "1minute",
    "3m": "3minute",
    "5m": "5minute",
    "15m": "15minute",
    "30m": "30minute",
    "1d": "day",
}

_V3_INTERVAL_MAP: dict[str, tuple[str, int, int]] = {
    # interval -> (unit, step, max_days_per_chunk)
    "1m": ("minutes", 1, 25),
    "3m": ("minutes", 3, 25),
    "5m": ("minutes", 5, 25),
    "15m": ("minutes", 15, 25),
    "30m": ("minutes", 30, 50),
    "1h": ("hours", 1, 50),
    "1d": ("days", 1, 365),
}


class UpstoxOptionsProvider:
    """Thread-safe Upstox Options API client reusing Market Lab's shared rate limiter."""

    def __init__(
        self,
        access_token: str | None = None,
        rate_limiter: UpstoxRateLimiter | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self._access_token = access_token if access_token is not None else config.UPSTOX_ACCESS_TOKEN
        self._rate_limiter = rate_limiter or default_rate_limiter
        self._transport = transport
        self._upstox_plus_entitled: bool | None = None
        self._upstox_plus_message: str = "Not yet probed"

    @property
    def has_token(self) -> bool:
        return bool(self._access_token and self._access_token.strip())

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._access_token}",
        }

    def _get_json(self, url: str, params: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        if not self.has_token:
            return 401, {
                "status": "error",
                "error_code": "MISSING_ACCESS_TOKEN",
                "message": "UPSTOX_ACCESS_TOKEN is not configured in backend/.env.",
            }
        try:
            if self._transport is None:
                self._rate_limiter.acquire(timeout=15.0)
            with httpx.Client(timeout=20.0, transport=self._transport) as client:
                resp = client.get(url, params=params, headers=self._headers())
            if resp.status_code == 429 and self._transport is None:
                self._rate_limiter.record_429()
            try:
                payload = resp.json()
            except Exception:
                payload = {"status": "error", "message": f"HTTP {resp.status_code}"}
            return resp.status_code, payload
        except RateLimitExceededError as rl_exc:
            logger.warning("Upstox Options rate limiter quota reached (%s): %s", url, rl_exc)
            return 429, {
                "status": "error",
                "error_code": "RATE_LIMIT_EXCEEDED",
                "message": str(rl_exc),
            }
        except Exception as exc:
            logger.warning("Upstox Options API call failed (%s): %s", url, type(exc).__name__)
            return 502, {"status": "error", "error_code": "UPSTREAM_UNREACHABLE", "message": str(exc)}

    @staticmethod
    def _extract_error(payload: dict[str, Any], status_code: int) -> tuple[str, str]:
        errors = payload.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            code = str(errors[0].get("errorCode") or errors[0].get("error_code") or f"HTTP_{status_code}")
            msg = str(errors[0].get("message") or "Upstream request rejected")
            return code, msg
        return str(payload.get("error_code") or f"HTTP_{status_code}"), str(payload.get("message") or "Request failed")

    # -------------------------------------------------------------------------
    # 1. Active Option Contracts API: GET /v2/option/contract
    # -------------------------------------------------------------------------
    def fetch_option_contracts(
        self,
        underlying_key: str = "NSE_INDEX|Nifty 50",
        expiry_date: str | None = None,
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        exp_filter: date | None = None
        if expiry_date and len(expiry_date) == 10 and expiry_date[4] == "-":
            try:
                exp_filter = date.fromisoformat(expiry_date)
            except ValueError:
                exp_filter = None

        if not force_refresh:
            cached = get_cached_option_contracts(underlying_key, expiry_date=exp_filter)
            if cached:
                return {
                    "status": "success",
                    "source": "postgresql_cache",
                    "underlying_key": underlying_key,
                    "expiry_date": expiry_date,
                    "count": len(cached),
                    "contracts": cached,
                }

        params: dict[str, Any] = {"instrument_key": underlying_key}
        if expiry_date:
            params["expiry_date"] = expiry_date
        status_code, payload = self._get_json("https://api.upstox.com/v2/option/contract", params=params)
        if status_code == 200 and payload.get("status") == "success":
            raw_list = payload.get("data") or []
            upsert_option_contracts(raw_list, is_expired=False)
            save_option_data_job(
                {
                    "id": f"optjob_{uuid4().hex[:10]}",
                    "job_type": "FETCH_ACTIVE_CONTRACTS",
                    "underlying_key": underlying_key,
                    "expiry_date": expiry_date,
                    "contract_count": len(raw_list),
                    "api_calls": 1,
                    "status": "COMPLETED",
                }
            )
            cached = get_cached_option_contracts(underlying_key, expiry_date=exp_filter)
            return {
                "status": "success",
                "source": "upstox_live",
                "underlying_key": underlying_key,
                "expiry_date": expiry_date,
                "count": len(cached),
                "contracts": cached,
            }

        err_code, err_msg = self._extract_error(payload, status_code)
        cached = get_cached_option_contracts(underlying_key, expiry_date=exp_filter)
        return {
            "status": "degraded" if cached else "error",
            "source": "postgresql_cache_fallback" if cached else "none",
            "error_code": err_code,
            "error_message": err_msg,
            "underlying_key": underlying_key,
            "count": len(cached),
            "contracts": cached,
        }

    # -------------------------------------------------------------------------
    # 2. Put/Call Option Chain API: GET /v2/option/chain
    # -------------------------------------------------------------------------
    def fetch_option_chain(
        self,
        underlying_key: str = "NSE_INDEX|Nifty 50",
        expiry_date: str | None = None,
    ) -> dict[str, Any]:
        if not expiry_date:
            contracts_res = self.fetch_option_contracts(underlying_key)
            all_exps = sorted({c["expiry"] for c in contracts_res.get("contracts", []) if c.get("expiry")})
            expiry_date = all_exps[0] if all_exps else "current_week"

        status_code, payload = self._get_json(
            "https://api.upstox.com/v2/option/chain",
            params={"instrument_key": underlying_key, "expiry_date": expiry_date},
        )
        if status_code == 200 and payload.get("status") == "success":
            raw_rows = payload.get("data") or []
            spot_price = float(raw_rows[0].get("underlying_spot_price") or 0.0) if raw_rows else 0.0
            strikes = sorted(float(r.get("strike_price") or 0.0) for r in raw_rows if r.get("strike_price"))
            atm_strike = min(strikes, key=lambda s: abs(s - spot_price)) if (strikes and spot_price > 0) else 0.0

            normalized_rows: list[dict[str, Any]] = []
            total_ce_oi = 0.0
            total_pe_oi = 0.0
            for r in raw_rows:
                strike = float(r.get("strike_price") or 0.0)
                ce_obj = r.get("call_options") or {}
                pe_obj = r.get("put_options") or {}
                ce_md = ce_obj.get("market_data") or {}
                pe_md = pe_obj.get("market_data") or {}
                ce_oi = float(ce_md.get("oi") or 0.0)
                pe_oi = float(pe_md.get("oi") or 0.0)
                total_ce_oi += ce_oi
                total_pe_oi += pe_oi

                ce_greeks = normalize_live_provider_greeks(ce_obj.get("option_greeks"))
                pe_greeks = normalize_live_provider_greeks(pe_obj.get("option_greeks"))

                ce_leg = {
                    "instrument_key": ce_obj.get("instrument_key"),
                    "ltp": float(ce_md.get("ltp") or 0.0),
                    "close_price": float(ce_md.get("close_price") or 0.0),
                    "bid_price": float(ce_md.get("bid_price") or 0.0),
                    "bid_qty": int(ce_md.get("bid_qty") or 0),
                    "ask_price": float(ce_md.get("ask_price") or 0.0),
                    "ask_qty": int(ce_md.get("ask_qty") or 0),
                    "volume": int(ce_md.get("volume") or 0),
                    "oi": ce_oi,
                    "prev_oi": float(ce_md.get("prev_oi") or 0.0),
                    "oi_change": round(ce_oi - float(ce_md.get("prev_oi") or 0.0), 2),
                    "iv": float(ce_greeks.get("iv") or 0.0),
                    "delta": float(ce_greeks.get("delta") or 0.0),
                    "gamma": float(ce_greeks.get("gamma") or 0.0),
                    "theta": float(ce_greeks.get("theta") or 0.0),
                    "vega": float(ce_greeks.get("vega") or 0.0),
                    "pop": float(ce_greeks.get("pop") or 0.0),
                    "greeks": ce_greeks,
                }

                pe_leg = {
                    "instrument_key": pe_obj.get("instrument_key"),
                    "ltp": float(pe_md.get("ltp") or 0.0),
                    "close_price": float(pe_md.get("close_price") or 0.0),
                    "bid_price": float(pe_md.get("bid_price") or 0.0),
                    "bid_qty": int(pe_md.get("bid_qty") or 0),
                    "ask_price": float(pe_md.get("ask_price") or 0.0),
                    "ask_qty": int(pe_md.get("ask_qty") or 0),
                    "volume": int(pe_md.get("volume") or 0),
                    "oi": pe_oi,
                    "prev_oi": float(pe_md.get("prev_oi") or 0.0),
                    "oi_change": round(pe_oi - float(pe_md.get("prev_oi") or 0.0), 2),
                    "iv": float(pe_greeks.get("iv") or 0.0),
                    "delta": float(pe_greeks.get("delta") or 0.0),
                    "gamma": float(pe_greeks.get("gamma") or 0.0),
                    "theta": float(pe_greeks.get("theta") or 0.0),
                    "vega": float(pe_greeks.get("vega") or 0.0),
                    "pop": float(pe_greeks.get("pop") or 0.0),
                    "greeks": pe_greeks,
                }

                normalized_rows.append(
                    {
                        "expiry": r.get("expiry") or expiry_date,
                        "strike_price": strike,
                        "is_atm": abs(strike - atm_strike) < 0.01,
                        "pcr": float(r["pcr"]) if r.get("pcr") is not None else 0.0,
                        "underlying_spot_price": spot_price,
                        "call_options": ce_leg,
                        "put_options": pe_leg,
                        "ce": ce_leg,
                        "pe": pe_leg,
                    }
                )

            aggregate_pcr = round(total_pe_oi / total_ce_oi, 4) if total_ce_oi > 0 else 0.0
            atm_row = next((row for row in normalized_rows if row["is_atm"]), None)
            atm_iv = None
            if atm_row:
                ce_iv = atm_row["ce"]["greeks"].get("iv_pct")
                pe_iv = atm_row["pe"]["greeks"].get("iv_pct")
                valid_ivs = [v for v in (ce_iv, pe_iv) if v is not None and v > 0]
                if valid_ivs:
                    atm_iv = round(sum(valid_ivs) / len(valid_ivs), 2)

            return {
                "status": "success",
                "source": "LIVE_PROVIDER_GREEKS",
                "greeks_source": "LIVE_PROVIDER_GREEKS",
                "underlying_key": underlying_key,
                "expiry_date": expiry_date,
                "underlying_spot_price": spot_price,
                "atm_strike": atm_strike,
                "atm_iv_pct": atm_iv,
                "pcr": aggregate_pcr,
                "aggregate_pcr": aggregate_pcr,
                "total_ce_oi": total_ce_oi,
                "total_pe_oi": total_pe_oi,
                "count": len(normalized_rows),
                "strikes_count": len(normalized_rows),
                "rows": normalized_rows,
                "chain": normalized_rows,
            }

        err_code, err_msg = self._extract_error(payload, status_code)
        return {
            "status": "error",
            "error_code": err_code,
            "error_message": err_msg,
            "underlying_key": underlying_key,
            "expiry_date": expiry_date,
            "pcr": 0.0,
            "aggregate_pcr": 0.0,
            "greeks_source": "GREEKS_UNAVAILABLE",
            "count": 0,
            "rows": [],
            "chain": [],
        }

    # -------------------------------------------------------------------------
    # 3. Expired Expiries API: GET /v2/expired-instruments/expiries
    # -------------------------------------------------------------------------
    def fetch_expiries(
        self,
        underlying_key: str = "NSE_INDEX|Nifty 50",
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        # Always ensure active contracts & expiries are synced first
        self.fetch_option_contracts(underlying_key)
        active_exps = get_cached_option_expiries(underlying_key)

        if not force_refresh and self._upstox_plus_entitled is False:
            return {
                "status": "partial",
                "upstox_plus_entitled": False,
                "upstox_plus_status": "UPSTOX_PLUS_ENTITLEMENT_REQUIRED",
                "upstox_plus_error_code": "UDAPI1149",
                "upstox_plus_message": self._upstox_plus_message,
                "expired_expiries": [],
                "active_expiries": [e["expiry_date"] for e in active_exps],
                "all_expiries": sorted({e["expiry_date"] for e in active_exps}),
            }

        status_code, payload = self._get_json(
            "https://api.upstox.com/v2/expired-instruments/expiries",
            params={"instrument_key": underlying_key},
        )
        if status_code == 200 and payload.get("status") == "success":
            self._upstox_plus_entitled = True
            self._upstox_plus_message = "Upstox Plus Expired Instruments API active."
            raw_dates = payload.get("data") or []
            return {
                "status": "success",
                "upstox_plus_entitled": True,
                "upstox_plus_status": "ACTIVE",
                "upstox_plus_message": self._upstox_plus_message,
                "expired_expiries": raw_dates,
                "active_expiries": [e["expiry_date"] for e in active_exps if not e.get("is_expired")],
                "all_expiries": sorted({*(e["expiry_date"] for e in active_exps), *raw_dates}),
            }

        err_code, err_msg = self._extract_error(payload, status_code)
        if err_code == "UDAPI1149":
            self._upstox_plus_entitled = False
            self._upstox_plus_message = err_msg
            return {
                "status": "partial",
                "upstox_plus_entitled": False,
                "upstox_plus_status": "UPSTOX_PLUS_ENTITLEMENT_REQUIRED",
                "upstox_plus_error_code": "UDAPI1149",
                "upstox_plus_message": err_msg,
                "expired_expiries": [],
                "active_expiries": [e["expiry_date"] for e in active_exps],
                "all_expiries": sorted({e["expiry_date"] for e in active_exps}),
            }

        return {
            "status": "partial",
            "upstox_plus_entitled": False,
            "upstox_plus_status": err_code,
            "upstox_plus_message": err_msg,
            "expired_expiries": [],
            "active_expiries": [e["expiry_date"] for e in active_exps],
            "all_expiries": sorted({e["expiry_date"] for e in active_exps}),
        }

    # -------------------------------------------------------------------------
    # 4. Expired Option Contracts API: GET /v2/expired-instruments/option/contract
    # -------------------------------------------------------------------------
    def fetch_expired_option_contracts(
        self,
        underlying_key: str,
        expiry_date: str,
    ) -> dict[str, Any]:
        status_code, payload = self._get_json(
            "https://api.upstox.com/v2/expired-instruments/option/contract",
            params={"instrument_key": underlying_key, "expiry_date": expiry_date},
        )
        if status_code == 200 and payload.get("status") == "success":
            self._upstox_plus_entitled = True
            contracts = payload.get("data") or []
            upsert_option_contracts(contracts, is_expired=True)
            return {
                "status": "success",
                "source": "upstox_expired_instruments",
                "underlying_key": underlying_key,
                "expiry_date": expiry_date,
                "count": len(contracts),
                "contracts": contracts,
            }

        err_code, err_msg = self._extract_error(payload, status_code)
        if err_code == "UDAPI1149":
            self._upstox_plus_entitled = False
            self._upstox_plus_message = err_msg
        return {
            "status": "error",
            "error_code": "UPSTOX_PLUS_ENTITLEMENT_REQUIRED" if err_code == "UDAPI1149" else err_code,
            "upstream_error_code": err_code,
            "error_message": err_msg,
            "underlying_key": underlying_key,
            "expiry_date": expiry_date,
            "count": 0,
            "contracts": [],
        }

    # -------------------------------------------------------------------------
    # 5 & 6. Option Contract Historical Candles (Expired V2 + Active V3 Chunked)
    # -------------------------------------------------------------------------
    def fetch_option_contract_candles(
        self,
        instrument_key: str,
        interval: str,
        start_date: date,
        end_date: date,
        *,
        expiry_date: date | None = None,
        is_expired_contract: bool = False,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        # Clamp query range to the contract's realistic listing horizon (90 days before expiry/end_date)
        effective_end = min(end_date, expiry_date) if expiry_date else end_date
        anchor_date = expiry_date or effective_end
        effective_start = max(start_date, anchor_date - timedelta(days=90))
        if effective_start > effective_end:
            effective_start = effective_end

        if not force_refresh:
            cached = get_cached_option_candles(instrument_key, interval, effective_start, effective_end)
            if cached:
                return {
                    "status": "success",
                    "source": "postgresql_cache",
                    "instrument_key": instrument_key,
                    "interval": interval,
                    "count": len(cached),
                    "candles": cached,
                }

        # Path A: Expired option contract key (e.g. NSE_FO|47982|17-04-2025)
        if is_expired_contract or instrument_key.count("|") >= 2:
            exp_int = _EXPIRED_INTERVAL_MAP.get(interval, "5minute")
            q_key = quote(instrument_key, safe="")
            url = (
                f"https://api.upstox.com/v2/expired-instruments/historical-candle/"
                f"{q_key}/{exp_int}/{effective_end.isoformat()}/{effective_start.isoformat()}"
            )
            status_code, payload = self._get_json(url)
            if status_code == 200 and payload.get("status") == "success":
                raw_candles = (payload.get("data") or {}).get("candles") or []
                parsed = self._parse_upstox_candle_rows(raw_candles)
                upsert_option_candles(instrument_key, interval, parsed, expiry_date=expiry_date, provider="upstox_expired")
                return {
                    "status": "success",
                    "source": "upstox_expired_historical_candle",
                    "instrument_key": instrument_key,
                    "interval": interval,
                    "count": len(parsed),
                    "candles": parsed,
                }
            err_code, err_msg = self._extract_error(payload, status_code)
            return {
                "status": "error",
                "error_code": "UPSTOX_PLUS_ENTITLEMENT_REQUIRED" if err_code == "UDAPI1149" else err_code,
                "upstream_error_code": err_code,
                "error_message": err_msg,
                "instrument_key": instrument_key,
                "interval": interval,
                "count": 0,
                "candles": [],
            }

        # Path B: Active / Listed NSE_FO Option Contract via V3 Historical Candle API
        # Walk backwards from effective_end to effective_start and stop early if pre-listing window is empty or rate-limited
        unit, step, max_days = _V3_INTERVAL_MAP.get(interval, ("minutes", 5, 25))
        q_key = quote(instrument_key, safe="")
        all_parsed: dict[int, dict[str, Any]] = {}
        cur_end = effective_end
        api_calls = 0
        last_err_code: str | None = None
        last_err_msg: str | None = None

        while cur_end >= effective_start:
            cur_start = max(effective_start, cur_end - timedelta(days=max_days))
            url = (
                f"https://api.upstox.com/v3/historical-candle/"
                f"{q_key}/{unit}/{step}/{cur_end.isoformat()}/{cur_start.isoformat()}"
            )
            status_code, payload = self._get_json(url)
            api_calls += 1
            if status_code == 200 and payload.get("status") == "success":
                raw_candles = (payload.get("data") or {}).get("candles") or []
                chunk_parsed = self._parse_upstox_candle_rows(raw_candles)
                for c in chunk_parsed:
                    all_parsed[c["time"]] = c
                # If an older chunk before the contract's listing date returns 0 candles, stop walking further back
                if not chunk_parsed and all_parsed:
                    break
            else:
                last_err_code, last_err_msg = self._extract_error(payload, status_code)
                break
            cur_end = cur_start - timedelta(days=1)

        sorted_candles = [all_parsed[k] for k in sorted(all_parsed.keys())]
        if sorted_candles:
            upsert_option_candles(instrument_key, interval, sorted_candles, expiry_date=expiry_date, provider="upstox_v3")
            return {
                "status": "success",
                "source": "upstox_v3_historical_candle",
                "instrument_key": instrument_key,
                "interval": interval,
                "api_calls": api_calls,
                "count": len(sorted_candles),
                "candles": sorted_candles,
            }

        # Fallback to any cached candles in PostgreSQL if upstream was rate-limited
        fallback_cached = get_cached_option_candles(instrument_key, interval, effective_start, effective_end)
        if fallback_cached:
            return {
                "status": "success",
                "source": "postgresql_cache_fallback",
                "instrument_key": instrument_key,
                "interval": interval,
                "api_calls": api_calls,
                "count": len(fallback_cached),
                "candles": fallback_cached,
            }

        return {
            "status": "error",
            "error_code": last_err_code or "OPTION_CANDLES_UNAVAILABLE",
            "error_message": last_err_msg or "No historical option premium candles returned for this contract and date range.",
            "instrument_key": instrument_key,
            "interval": interval,
            "api_calls": api_calls,
            "count": 0,
            "candles": [],
        }

    @staticmethod
    def _parse_upstox_candle_rows(raw_candles: list[Any]) -> list[dict[str, Any]]:
        parsed: list[dict[str, Any]] = []
        for row in raw_candles:
            if not isinstance(row, (list, tuple)) or len(row) < 5:
                continue
            try:
                dt = datetime.fromisoformat(str(row[0]))
                ts = int(dt.timestamp())
                o = float(row[1])
                h = float(row[2])
                l = float(row[3])
                c = float(row[4])
                vol = int(row[5]) if len(row) > 5 and row[5] is not None else 0
                oi = int(row[6]) if len(row) > 6 and row[6] is not None else 0
                if o > 0 and h > 0 and l > 0 and c > 0:
                    parsed.append(
                        {
                            "time": ts,
                            "open": o,
                            "high": h,
                            "low": l,
                            "close": c,
                            "volume": vol,
                            "open_interest": oi,
                        }
                    )
            except Exception:
                continue
        parsed.sort(key=lambda x: x["time"])
        return parsed

    # -------------------------------------------------------------------------
    # 7. Brokerage Details API: GET /v2/charges/brokerage
    # -------------------------------------------------------------------------
    def fetch_live_brokerage_estimate(
        self,
        instrument_token: str,
        quantity: int,
        price: float,
        transaction_type: str = "BUY",
        product: str = "D",
    ) -> dict[str, Any]:
        status_code, payload = self._get_json(
            "https://api.upstox.com/v2/charges/brokerage",
            params={
                "instrument_token": instrument_token,
                "quantity": int(quantity),
                "product": product,
                "transaction_type": transaction_type.upper(),
                "price": float(price),
            },
        )
        if status_code == 200 and payload.get("status") == "success":
            charges = (payload.get("data") or {}).get("charges") or {}
            taxes = charges.get("taxes") or {}
            other = charges.get("otherTaxes") or charges.get("other_charges") or {}
            return {
                "status": "success",
                "source": "upstox_brokerage_api_v2",
                "total": float(charges.get("total") or 0.0),
                "brokerage": float(charges.get("brokerage") or 0.0),
                "gst": float(taxes.get("gst") or 0.0),
                "stt": float(taxes.get("stt") or 0.0),
                "stamp_duty": float(taxes.get("stamp_duty") or 0.0),
                "transaction": float(other.get("transaction") or 0.0),
                "clearing": float(other.get("clearing") or 0.0),
                "ipft": float(other.get("ipft") or 0.0),
                "sebi_turnover": float(other.get("sebi_turnover") or 0.0),
            }
        err_code, err_msg = self._extract_error(payload, status_code)
        return {
            "status": "error",
            "error_code": err_code,
            "error_message": err_msg,
        }


_default_options_provider: UpstoxOptionsProvider | None = None


def get_options_provider() -> UpstoxOptionsProvider:
    global _default_options_provider
    if _default_options_provider is None:
        _default_options_provider = UpstoxOptionsProvider()
    return _default_options_provider
