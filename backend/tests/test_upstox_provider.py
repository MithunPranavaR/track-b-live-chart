from __future__ import annotations

import gzip
import json
from datetime import date, datetime, timezone

import httpx
import pytest

from app.providers.upstox import UpstoxClient, UpstoxProviderError, _master_payload, normalize_candles


def test_instrument_master_gzip_payload_is_parsed() -> None:
    payload = json.dumps([
        {"segment": "NSE_INDEX", "name": "Nifty 50", "exchange": "NSE", "instrument_type": "INDEX", "instrument_key": "NSE_INDEX|KEY-FROM-MASTER", "trading_symbol": "NIFTY 50"},
        {"segment": "NSE_EQ", "name": "RELIANCE INDUSTRIES LTD", "exchange": "NSE", "instrument_type": "EQ", "instrument_key": "NSE_EQ|ISIN-FROM-MASTER", "trading_symbol": "RELIANCE"},
        {"segment": "NSE_FO", "name": "NIFTY 50 FUT", "exchange": "NSE", "instrument_type": "FUT", "instrument_key": "NSE_FO|NOT-INDEX", "trading_symbol": "NIFTY"},
    ]).encode()
    assert _master_payload(gzip.compress(payload))[0]["instrument_key"] == "NSE_INDEX|KEY-FROM-MASTER"


def test_supported_instruments_are_resolved_from_master_without_guessing_keys() -> None:
    master = [
        {"segment": "NSE_INDEX", "name": "Nifty Bank", "exchange": "NSE", "instrument_type": "INDEX", "instrument_key": "NSE_INDEX|BANK-KEY", "trading_symbol": "NIFTY BANK"},
        {"segment": "NSE_INDEX", "name": "Nifty 50", "exchange": "NSE", "instrument_type": "INDEX", "instrument_key": "NSE_INDEX|MASTER-KEY-123", "trading_symbol": "NIFTY 50"},
        {"segment": "NSE_EQ", "name": "RELIANCE INDUSTRIES LTD", "exchange": "NSE", "instrument_type": "EQ", "instrument_key": "NSE_EQ|MASTER-RELIANCE-KEY", "trading_symbol": "RELIANCE"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "assets.example.test"
        return httpx.Response(200, content=gzip.compress(json.dumps(master).encode()))

    client = UpstoxClient("local-test-token", instrument_master_url="https://assets.example.test/NSE.json.gz", transport=httpx.MockTransport(handler))
    instruments = client.list_instruments()
    assert instruments[0].symbol == "NIFTY 50"
    assert instruments[0].instrument_key == "NSE_INDEX|MASTER-KEY-123"
    assert instruments[0].demo_only is False
    assert instruments[0].has_meaningful_volume is False
    reliance = next(item for item in instruments if item.symbol == "RELIANCE")
    assert reliance.instrument_key == "NSE_EQ|MASTER-RELIANCE-KEY"
    assert reliance.has_meaningful_volume is True


def test_upstox_candles_are_timezone_normalized_sorted_and_deduplicated() -> None:
    # Provider sample is deliberately out of order and repeats 09:16 to exercise merge safety.
    rows = [
        ["2026-10-14T09:16:00+05:30", 101, 104, 100, 103, 120, 0],
        ["2026-10-14T09:15:00+05:30", 99, 102, 98, 101, 80, 0],
        ["2026-10-14T09:16:00+05:30", 101, 105, 100, 104, 121, 0],
    ]
    candles = normalize_candles(rows, has_meaningful_volume=True)
    assert len(candles) == 2
    assert candles[0]["time"] == int(datetime(2026, 10, 14, 3, 45, tzinfo=timezone.utc).timestamp())
    assert candles[0]["volume"] == 80
    assert candles[1]["close"] == 104
    assert candles[1]["volume"] == 121
    assert candles[0]["time"] < candles[1]["time"]


def test_index_volume_is_always_omitted_even_if_provider_has_a_number() -> None:
    candle = normalize_candles(
        [["2026-10-14T09:15:00+05:30", 25000, 25010, 24990, 25005, 999999, 0]],
        has_meaningful_volume=False,
    )[0]
    assert candle["volume"] is None


def test_naive_timestamp_and_invalid_ohlc_are_rejected() -> None:
    with pytest.raises(ValueError, match="timezone offset"):
        normalize_candles([["2026-10-14T09:15:00", 100, 102, 99, 101, 10, 0]], has_meaningful_volume=True)
    with pytest.raises(ValueError, match="invalid OHLC"):
        normalize_candles([["2026-10-14T09:15:00+05:30", 100, 98, 99, 101, 10, 0]], has_meaningful_volume=True)


def test_missing_token_error_never_contains_a_token() -> None:
    client = UpstoxClient("   ")
    # BOD master files are public, but market-data API requests require a token.
    # Check the explicit guard without making a network request.
    with pytest.raises(UpstoxProviderError) as auth_error:
        client._require_token()
    assert auth_error.value.status_code == 503
    assert "UPSTOX_ACCESS_TOKEN" in auth_error.value.detail
    assert "Bearer" not in auth_error.value.detail


def test_historical_request_uses_v3_path_bearer_header_and_normalized_candles() -> None:
    from app.schemas.market import InstrumentOut

    observed: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["path"] = request.url.raw_path.decode()
        observed["authorization"] = request.headers.get("Authorization", "")
        return httpx.Response(200, json={
            "status": "success",
            "data": {"candles": [
                ["2026-10-14T09:16:00+05:30", 25001, 25005, 24999, 25003, 0, 0],
                ["2026-10-14T09:15:00+05:30", 24995, 25002, 24990, 25001, 0, 0],
            ]},
        })

    client = UpstoxClient("unit-test-token", api_base_url="https://api.example.test", transport=httpx.MockTransport(handler))
    instrument = InstrumentOut(
        instrument_key="NSE_INDEX|KEY-FROM-MASTER", symbol="NIFTY 50", name="Nifty 50",
        exchange="NSE", segment="INDEX", demo_only=False, has_meaningful_volume=False,
    )
    candles, source = client._fetch_date(instrument, "1m", date(2026, 10, 14))
    assert source == "upstox_historical"
    assert "/v3/historical-candle/NSE_INDEX%7CKEY-FROM-MASTER/minutes/1/2026-10-14/2026-10-14" in observed["path"]
    assert observed["authorization"] == "Bearer unit-test-token"
    assert [candle["time"] for candle in candles] == sorted(candle["time"] for candle in candles)
    assert all(candle["volume"] is None for candle in candles)


def test_auth_error_is_sanitized_and_does_not_echo_upstream_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "token local-test-token should not be logged"})

    client = UpstoxClient("local-test-token", api_base_url="https://api.example.test", transport=httpx.MockTransport(handler))
    with pytest.raises(UpstoxProviderError) as error:
        client._get("https://api.example.test/v3/history", auth=True)
    assert error.value.status_code == 401
    assert "local-test-token" not in error.value.detail
    assert "Authorization" not in error.value.detail


def test_market_feed_authorization_returns_one_use_websocket_url_without_logging_token() -> None:
    from app.providers.upstox import UpstoxClient

    observed = {}

    def handler(request: httpx.Request) -> httpx.Response:
        observed["path"] = request.url.path
        observed["authorization"] = request.headers.get("Authorization")
        return httpx.Response(200, json={
            "status": "success",
            "data": {"authorized_redirect_uri": "wss://feed.example.test/stream?code=one-use-secret"},
        })

    client = UpstoxClient("unit-test-token", api_base_url="https://api.example.test", transport=httpx.MockTransport(handler))
    assert client.authorize_market_feed() == "wss://feed.example.test/stream?code=one-use-secret"
    assert observed["path"] == "/v3/feed/market-data-feed/authorize"
    assert observed["authorization"] == "Bearer unit-test-token"


def test_market_feed_authorization_rejects_non_wss_url() -> None:
    client = UpstoxClient(
        "unit-test-token",
        api_base_url="https://api.example.test",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={
            "status": "success", "data": {"authorized_redirect_uri": "https://not-a-websocket.example/"},
        })),
    )
    with pytest.raises(UpstoxProviderError, match="invalid market-feed WebSocket URL"):
        client.authorize_market_feed()


def test_400_error_includes_safe_upstox_error_code_without_leaking_secrets() -> None:
    client_safe = UpstoxClient(
        "unit-test-token",
        api_base_url="https://api.example.test",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                400,
                json={
                    "status": "error",
                    "errors": [{"errorCode": "UDAPI1148", "message": "Invalid date range"}],
                },
            )
        ),
    )
    with pytest.raises(UpstoxProviderError) as safe_err:
        client_safe._get("https://api.example.test/v3/historical-candle", auth=True)
    assert safe_err.value.status_code == 422
    assert "UDAPI1148: Invalid date range" in safe_err.value.detail

    client_secret = UpstoxClient(
        "unit-test-token",
        api_base_url="https://api.example.test",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                400,
                json={
                    "status": "error",
                    "errors": [{"errorCode": "UDAPI9999", "message": "Rejected Bearer unit-test-token"}],
                },
            )
        ),
    )
    with pytest.raises(UpstoxProviderError) as secret_err:
        client_secret._get("https://api.example.test/v3/historical-candle", auth=True)
    assert secret_err.value.status_code == 422
    assert "UDAPI9999" in secret_err.value.detail
    assert "unit-test-token" not in secret_err.value.detail
    assert "Bearer" not in secret_err.value.detail
