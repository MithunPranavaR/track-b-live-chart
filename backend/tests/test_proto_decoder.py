from __future__ import annotations

from app.providers.proto_decoder import FeedResponse, decode_feed_response


def test_market_status_binary_protobuf_decodes_segment_state() -> None:
    response = FeedResponse()
    response.type = 2  # market_info
    response.currentTs = 1_792_410_000_000
    response.marketInfo.segmentStatus["NSE_INDEX"] = 2  # NORMAL_OPEN
    events = decode_feed_response(response.SerializeToString(), has_meaningful_volume=False)
    assert events == [{
        "type": "market_status",
        "current_ts_ms": 1_792_410_000_000,
        "segment_status": {"NSE_INDEX": "NORMAL_OPEN"},
    }]


def test_index_full_feed_binary_protobuf_decodes_ltp_and_i1_ohlc() -> None:
    response = FeedResponse()
    response.type = 1  # live_feed
    response.currentTs = 1_792_410_000_000
    feed = response.feeds["NSE_INDEX|Nifty 50"]
    index = feed.fullFeed.indexFF
    index.ltpc.ltp = 23_112.5
    index.ltpc.ltt = 1_792_410_000_000
    index.ltpc.cp = 23_100.0
    minute = index.marketOHLC.ohlc.add()
    minute.interval = "I1"
    minute.ts = 1_792_410_000_000
    minute.open = 23_105.0
    minute.high = 23_120.0
    minute.low = 23_100.0
    minute.close = 23_112.5
    minute.vol = 999_999  # Must be omitted for index instruments.

    [event] = decode_feed_response(response.SerializeToString(), has_meaningful_volume=False)
    assert event["type"] == "market_update"
    assert event["instrument_key"] == "NSE_INDEX|Nifty 50"
    assert event["feed_type"] == "live_feed"
    assert event["ltp"] == 23_112.5
    assert event["provider_candles"] == [{
        "interval": "I1",
        "time": 1_792_410_000,
        "open": 23_105.0,
        "high": 23_120.0,
        "low": 23_100.0,
        "close": 23_112.5,
        "volume": None,
    }]


def test_equity_i1_feed_retains_provider_volume() -> None:
    response = FeedResponse()
    response.type = 1
    feed = response.feeds["NSE_EQ|TEST"]
    market = feed.fullFeed.marketFF
    market.ltpc.ltp = 101.25
    candle = market.marketOHLC.ohlc.add()
    candle.interval = "I1"
    candle.ts = 1_792_410_000_000
    candle.open = 101.0
    candle.high = 101.5
    candle.low = 100.75
    candle.close = 101.25
    candle.vol = 134

    [event] = decode_feed_response(response.SerializeToString(), has_meaningful_volume=True)
    assert event["provider_candles"][0]["volume"] == 134


def test_bad_ohlc_from_provider_is_dropped() -> None:
    response = FeedResponse()
    response.type = 1
    feed = response.feeds["NSE_INDEX|Nifty 50"].fullFeed.indexFF
    feed.ltpc.ltp = 100.0
    candle = feed.marketOHLC.ohlc.add()
    candle.interval = "I1"
    candle.ts = 1_792_410_000_000
    candle.open = 100.0
    candle.high = 98.0
    candle.low = 99.0
    candle.close = 101.0
    events = decode_feed_response(response.SerializeToString(), has_meaningful_volume=False)
    assert events[0]["provider_candles"] == []
