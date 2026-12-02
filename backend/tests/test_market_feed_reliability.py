from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone

import httpx
import pytest

from app.main import _emit_history_reconciliation, reconnect_delay
from app.providers.upstox import UpstoxClient, UpstoxProviderError
from app.schemas.market import InstrumentOut


def _nifty() -> InstrumentOut:
    return InstrumentOut(
        instrument_key="NSE_INDEX|Nifty 50",
        symbol="NIFTY 50",
        name="Nifty 50",
        exchange="NSE",
        segment="INDEX",
        demo_only=False,
        has_meaningful_volume=False,
    )


def test_reconnect_delay_increases_and_is_bounded() -> None:
    delays = [reconnect_delay(attempt, random_value=0.5) for attempt in range(1, 8)]
    assert delays[:5] == [1.0, 2.0, 4.0, 8.0, 16.0]
    assert all(0 < delay <= 30.0 for delay in delays)
    assert delays[-1] == 30.0
    assert reconnect_delay(6, random_value=0.0) <= 30.0
    assert reconnect_delay(6, random_value=1.0) <= 30.0


def test_history_snapshot_cache_suppresses_duplicate_rest_requests() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={
            "status": "success",
            "data": {"candles": [[
                "2026-10-19T09:15:00+05:30", 25000, 25005, 24995, 25002, 99, 0
            ]]},
        })

    client = UpstoxClient(
        "safe-test-token",
        api_base_url="https://api.example.test",
        transport=httpx.MockTransport(handler),
    )
    # Use a local test date explicitly. Current day routes through the intraday V3 endpoint.
    from zoneinfo import ZoneInfo
    today_ist = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    first = client.fetch_history(_nifty(), "1m", today_ist)
    second = client.fetch_history(_nifty(), "1m", today_ist)

    assert calls == 1
    assert first == second
    assert first[1] == "upstox_intraday"


def test_http_429_sets_cooldown_and_prevents_immediate_second_request() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "90"}, json={"message": "rate limit"})

    client = UpstoxClient("safe-test-token", api_base_url="https://api.example.test", transport=httpx.MockTransport(handler))
    with pytest.raises(UpstoxProviderError) as first:
        client._get("https://api.example.test/test", auth=True)
    with pytest.raises(UpstoxProviderError) as second:
        client._get("https://api.example.test/test", auth=True)

    assert first.value.status_code == 429
    assert second.value.status_code == 429
    assert calls == 1
    assert "cooldown" in second.value.detail.lower()


def test_reconciliation_is_cooldown_limited_and_emits_candles(monkeypatch) -> None:
    from app import main

    class FakeSocket:
        def __init__(self) -> None:
            self.events: list[dict] = []

        async def send_json(self, payload: dict) -> None:
            self.events.append(payload)

    class FakeProvider:
        def __init__(self) -> None:
            self.calls = 0

        def fetch_intraday_reconciliation(self, instrument, interval):
            self.calls += 1
            return date(2026, 10, 19), "upstox_intraday", [{
                "time": int(datetime(2026, 10, 19, 3, 45, tzinfo=timezone.utc).timestamp()),
                "open": 25000.0, "high": 25005.0, "low": 24995.0,
                "close": 25002.0, "volume": None,
            }], None

    fake_socket = FakeSocket()
    provider = FakeProvider()
    monkeypatch.setattr(main, "upstox_client", provider)
    monkeypatch.setattr(main, "upsert_candles", lambda *args, **kwargs: 1)
    key = (_nifty().instrument_key, "1m")
    main._last_reconciliation_at.pop(key, None)

    async def run() -> None:
        await _emit_history_reconciliation(fake_socket, instrument=_nifty(), interval="1m")
        await _emit_history_reconciliation(fake_socket, instrument=_nifty(), interval="1m")

    asyncio.run(run())
    assert provider.calls == 1
    assert fake_socket.events[0]["type"] == "history_reconciliation"
    assert fake_socket.events[0]["status"] == "complete"
    assert fake_socket.events[0]["candles"][0]["close"] == 25002.0
    assert fake_socket.events[1]["status"] == "deferred"
    assert "protect the Upstox API" in fake_socket.events[1]["message"]
    main._last_reconciliation_at.pop(key, None)


def test_failed_reconciliation_does_not_raise_into_live_stream(monkeypatch) -> None:
    from app import main

    class FakeSocket:
        def __init__(self) -> None:
            self.events: list[dict] = []

        async def send_json(self, payload: dict) -> None:
            self.events.append(payload)

    class FakeProvider:
        def fetch_intraday_reconciliation(self, instrument, interval):
            raise UpstoxProviderError(429, "Upstox rate limit reached; retry later.")

    fake_socket = FakeSocket()
    monkeypatch.setattr(main, "upstox_client", FakeProvider())
    key = (_nifty().instrument_key, "1m")
    main._last_reconciliation_at.pop(key, None)
    asyncio.run(_emit_history_reconciliation(fake_socket, instrument=_nifty(), interval="1m"))

    assert fake_socket.events[0]["type"] == "history_reconciliation"
    assert fake_socket.events[0]["status"] == "error"
    assert "live stream will continue" in fake_socket.events[0]["message"]
    main._last_reconciliation_at.pop(key, None)


def test_active_segment_idle_timeout_raises_so_controller_can_reconnect(monkeypatch) -> None:
    from app import main
    from app.providers.proto_decoder import FeedResponse

    market_info = FeedResponse()
    market_info.type = 2  # market_info
    market_info.marketInfo.segmentStatus["NSE_INDEX"] = 2  # NORMAL_OPEN
    open_status_frame = market_info.SerializeToString()

    class FakeSocket:
        def __init__(self) -> None:
            self.events: list[dict] = []

        async def send_json(self, payload: dict) -> None:
            self.events.append(payload)

    class FakeUpstream:
        def __init__(self) -> None:
            self.calls = 0

        async def recv(self) -> bytes:
            self.calls += 1
            if self.calls == 1:
                return open_status_frame
            await asyncio.sleep(1)
            return b""  # should be pre-empted by the short test timeout

    monkeypatch.setattr(main, "UPSTREAM_ACTIVE_IDLE_TIMEOUT_SECONDS", 0.01)
    fake_socket = FakeSocket()
    upstream = FakeUpstream()

    result = asyncio.run(main._relay_upstox_frames(
        fake_socket,
        upstream,
        instrument_key=_nifty().instrument_key,
        has_meaningful_volume=False,
        exchange_segment="NSE_INDEX",
    ))
    assert result is False
    assert fake_socket.events[0]["type"] == "market_status"
    assert fake_socket.events[-1]["status"] == "stale"
    assert "reconnecting" in fake_socket.events[-1]["message"]
