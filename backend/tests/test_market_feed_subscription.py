from __future__ import annotations
import json

from app.main import _build_feed_subscription_frame


def test_feed_v3_subscription_is_binary_json_frame_for_one_resolved_instrument() -> None:
    instrument_key = "NSE_INDEX|Nifty 50"
    frame = _build_feed_subscription_frame(instrument_key)

    assert isinstance(frame, bytes)
    subscription = json.loads(frame.decode("utf-8"))
    assert subscription["guid"]
    assert subscription["method"] == "sub"
    assert subscription["data"]["mode"] == "full"
    assert subscription["data"]["instrumentKeys"] == [instrument_key]


def test_websocket_reports_missing_upstox_token_without_exposing_secret(monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from app import config, main
    from app.main import app

    class MissingTokenClient:
        configured = False

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")
    monkeypatch.setattr(main, "upstox_client", MissingTokenClient())
    with TestClient(app) as client:
        with client.websocket_connect("/ws/market?instrument_key=NSE_INDEX%7CNifty%2050&interval=1m") as socket:
            first = socket.receive_json()
            second = socket.receive_json()
    assert first["status"] == "connecting"
    assert second["status"] == "auth_failed"
    assert "Analytics Token is missing" in second["message"]
    assert "Bearer" not in second["message"]


def test_websocket_accepts_plus_encoded_instrument_key_and_reports_missing_token(monkeypatch) -> None:
    """Browser URLSearchParams encodes spaces as '+', so the handshake must not reject it."""
    from fastapi.testclient import TestClient
    from app import config, main
    from app.main import app

    class MissingTokenClient:
        configured = False

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")
    monkeypatch.setattr(main, "upstox_client", MissingTokenClient())
    with TestClient(app) as client:
        with client.websocket_connect("/ws/market?instrument_key=NSE_INDEX%7CNifty+50&interval=1m") as socket:
            first = socket.receive_json()
            second = socket.receive_json()
    assert first["status"] == "connecting"
    assert second["status"] == "auth_failed"


def test_websocket_accepts_then_reports_missing_instrument_key(monkeypatch) -> None:
    """A malformed browser request should get a useful status event, not a handshake 403."""
    from fastapi.testclient import TestClient
    from app import config, main
    from app.main import app

    monkeypatch.setattr(config, "MARKET_DATA_MODE", "upstox")
    with TestClient(app) as client:
        with client.websocket_connect("/ws/market?interval=1m") as socket:
            first = socket.receive_json()
            second = socket.receive_json()
    assert first["status"] == "connecting"
    assert second["status"] == "error"
    assert "instrument_key" in second["message"]
