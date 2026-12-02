"""Decode the official Upstox Market Data Feed V3 Protobuf message.

The field numbers/types mirror Upstox's published MarketDataFeedV3.proto.
The full upstream schema is kept in proto/MarketDataFeedV3.proto for review.
A small dynamic descriptor avoids requiring `protoc` on the user's Windows setup.
"""
from __future__ import annotations

import math
from typing import Any

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory, wrappers_pb2

_PACKAGE = "com.upstox.marketdatafeederv3udapi.rpc.proto"
_FILE_NAME = "market_data_feed_v3_dynamic.proto"
_TYPE_DOUBLE = descriptor_pb2.FieldDescriptorProto.TYPE_DOUBLE
_TYPE_INT64 = descriptor_pb2.FieldDescriptorProto.TYPE_INT64
_TYPE_STRING = descriptor_pb2.FieldDescriptorProto.TYPE_STRING
_TYPE_BOOL = descriptor_pb2.FieldDescriptorProto.TYPE_BOOL
_TYPE_ENUM = descriptor_pb2.FieldDescriptorProto.TYPE_ENUM
_TYPE_MESSAGE = descriptor_pb2.FieldDescriptorProto.TYPE_MESSAGE
_LABEL_OPTIONAL = descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL
_LABEL_REPEATED = descriptor_pb2.FieldDescriptorProto.LABEL_REPEATED


def _build_feed_response_class():
    pool = descriptor_pool.DescriptorPool()
    pool.AddSerializedFile(wrappers_pb2.DESCRIPTOR.serialized_pb)
    file_proto = descriptor_pb2.FileDescriptorProto(
        name=_FILE_NAME,
        package=_PACKAGE,
        syntax="proto3",
        dependency=["google/protobuf/wrappers.proto"],
    )

    def enum(parent, name: str, values: list[tuple[str, int]]):
        target = parent.enum_type.add() if hasattr(parent, "enum_type") else parent.enum_type.add()
        target.name = name
        for value_name, number in values:
            value = target.value.add()
            value.name = value_name
            value.number = number
        return target

    def add_enum(name: str, values: list[tuple[str, int]]):
        target = file_proto.enum_type.add()
        target.name = name
        for value_name, number in values:
            value = target.value.add()
            value.name = value_name
            value.number = number

    def message(name: str, parent=None):
        holder = file_proto.message_type if parent is None else parent.nested_type
        target = holder.add()
        target.name = name
        return target

    def field(msg, name: str, number: int, field_type: int, *, type_name: str | None = None,
              label: int = _LABEL_OPTIONAL, oneof: str | None = None):
        item = msg.field.add()
        item.name = name
        item.number = number
        item.type = field_type
        item.label = label
        if type_name:
            item.type_name = type_name
        if oneof:
            oneof_index = next((i for i, entry in enumerate(msg.oneof_decl) if entry.name == oneof), None)
            if oneof_index is None:
                oneof_index = len(msg.oneof_decl)
                msg.oneof_decl.add().name = oneof
            item.oneof_index = oneof_index
        return item

    add_enum("Type", [("initial_feed", 0), ("live_feed", 1), ("market_info", 2)])
    add_enum("RequestMode", [("ltpc", 0), ("full_d5", 1), ("option_greeks", 2), ("full_d30", 3)])
    add_enum("MarketStatus", [("PRE_OPEN_START", 0), ("PRE_OPEN_END", 1), ("NORMAL_OPEN", 2), ("NORMAL_CLOSE", 3), ("CLOSING_START", 4), ("CLOSING_END", 5)])

    ltpc = message("LTPC")
    field(ltpc, "ltp", 1, _TYPE_DOUBLE)
    field(ltpc, "ltt", 2, _TYPE_INT64)
    field(ltpc, "ltq", 3, _TYPE_INT64)
    field(ltpc, "cp", 4, _TYPE_DOUBLE)
    field(ltpc, "iep", 5, _TYPE_MESSAGE, type_name=".google.protobuf.DoubleValue")

    quote = message("Quote")
    field(quote, "bidQ", 1, _TYPE_INT64)
    field(quote, "bidP", 2, _TYPE_DOUBLE)
    field(quote, "askQ", 3, _TYPE_INT64)
    field(quote, "askP", 4, _TYPE_DOUBLE)

    market_level = message("MarketLevel")
    field(market_level, "bidAskQuote", 1, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.Quote", label=_LABEL_REPEATED)

    ohlc = message("OHLC")
    field(ohlc, "interval", 1, _TYPE_STRING)
    field(ohlc, "open", 2, _TYPE_DOUBLE)
    field(ohlc, "high", 3, _TYPE_DOUBLE)
    field(ohlc, "low", 4, _TYPE_DOUBLE)
    field(ohlc, "close", 5, _TYPE_DOUBLE)
    field(ohlc, "vol", 6, _TYPE_INT64)
    field(ohlc, "ts", 7, _TYPE_INT64)

    market_ohlc = message("MarketOHLC")
    field(market_ohlc, "ohlc", 1, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.OHLC", label=_LABEL_REPEATED)

    greeks = message("OptionGreeks")
    for n, name in enumerate(("delta", "theta", "gamma", "vega", "rho"), start=1):
        field(greeks, name, n, _TYPE_DOUBLE)

    market_full = message("MarketFullFeed")
    field(market_full, "ltpc", 1, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.LTPC")
    field(market_full, "marketLevel", 2, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.MarketLevel")
    field(market_full, "optionGreeks", 3, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.OptionGreeks")
    field(market_full, "marketOHLC", 4, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.MarketOHLC")
    for name, number, field_type in (("atp", 5, _TYPE_DOUBLE), ("vtt", 6, _TYPE_INT64), ("oi", 7, _TYPE_DOUBLE),
                                     ("iv", 8, _TYPE_DOUBLE), ("tbq", 9, _TYPE_DOUBLE), ("tsq", 10, _TYPE_DOUBLE),
                                     ("iep", 11, _TYPE_DOUBLE), ("rp", 12, _TYPE_DOUBLE), ("ieq", 13, _TYPE_INT64),
                                     ("iiqTotal", 14, _TYPE_INT64), ("iiqM", 15, _TYPE_INT64), ("casEligible", 16, _TYPE_BOOL)):
        field(market_full, name, number, field_type)

    index_full = message("IndexFullFeed")
    field(index_full, "ltpc", 1, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.LTPC")
    field(index_full, "marketOHLC", 2, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.MarketOHLC")

    full_feed = message("FullFeed")
    field(full_feed, "marketFF", 1, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.MarketFullFeed", oneof="FullFeedUnion")
    field(full_feed, "indexFF", 2, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.IndexFullFeed", oneof="FullFeedUnion")

    first_level = message("FirstLevelWithGreeks")
    field(first_level, "ltpc", 1, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.LTPC")
    field(first_level, "firstDepth", 2, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.Quote")
    field(first_level, "optionGreeks", 3, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.OptionGreeks")
    field(first_level, "vtt", 4, _TYPE_INT64)
    field(first_level, "oi", 5, _TYPE_DOUBLE)
    field(first_level, "iv", 6, _TYPE_DOUBLE)

    feed = message("Feed")
    field(feed, "ltpc", 1, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.LTPC", oneof="FeedUnion")
    field(feed, "fullFeed", 2, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.FullFeed", oneof="FeedUnion")
    field(feed, "firstLevelWithGreeks", 3, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.FirstLevelWithGreeks", oneof="FeedUnion")
    field(feed, "requestMode", 4, _TYPE_ENUM, type_name=f".{_PACKAGE}.RequestMode")

    status_info = message("StatusInfo")
    field(status_info, "status", 1, _TYPE_STRING)
    field(status_info, "updatedTime", 2, _TYPE_INT64)

    market_info = message("MarketInfo")
    for entry_name, value_type, value_name in (
        ("SegmentStatusEntry", _TYPE_ENUM, f".{_PACKAGE}.MarketStatus"),
        ("CasMarketStatusEntry", _TYPE_MESSAGE, f".{_PACKAGE}.StatusInfo"),
        ("PreOpenSessionStatusEntry", _TYPE_MESSAGE, f".{_PACKAGE}.StatusInfo"),
    ):
        entry = message(entry_name, market_info)
        entry.options.map_entry = True
        field(entry, "key", 1, _TYPE_STRING)
        field(entry, "value", 2, value_type, type_name=value_name)
    field(market_info, "segmentStatus", 1, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.MarketInfo.SegmentStatusEntry", label=_LABEL_REPEATED)
    field(market_info, "casMarketStatus", 2, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.MarketInfo.CasMarketStatusEntry", label=_LABEL_REPEATED)
    field(market_info, "preOpenSessionStatus", 3, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.MarketInfo.PreOpenSessionStatusEntry", label=_LABEL_REPEATED)

    response = message("FeedResponse")
    entries = message("FeedsEntry", response)
    entries.options.map_entry = True
    field(entries, "key", 1, _TYPE_STRING)
    field(entries, "value", 2, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.Feed")
    field(response, "type", 1, _TYPE_ENUM, type_name=f".{_PACKAGE}.Type")
    field(response, "feeds", 2, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.FeedResponse.FeedsEntry", label=_LABEL_REPEATED)
    field(response, "currentTs", 3, _TYPE_INT64)
    field(response, "marketInfo", 4, _TYPE_MESSAGE, type_name=f".{_PACKAGE}.MarketInfo")

    descriptor = pool.Add(file_proto)
    return message_factory.GetMessageClass(descriptor.message_types_by_name["FeedResponse"]), descriptor


FeedResponse, FEED_DESCRIPTOR = _build_feed_response_class()


def _epoch_seconds(raw: int) -> int | None:
    if raw <= 0:
        return None
    return int(raw // 1000) if raw >= 10**12 else int(raw)


def _valid_ohlc(open_price: float, high: float, low: float, close: float) -> bool:
    values = (open_price, high, low, close)
    return all(math.isfinite(value) and value > 0 for value in values) and high >= max(open_price, close, low) and low <= min(open_price, close, high)


def decode_feed_response(payload: bytes, *, has_meaningful_volume: bool) -> list[dict[str, Any]]:
    """Decode one binary FeedResponse and return sanitized normalized events."""
    response = FeedResponse()
    response.ParseFromString(payload)
    current_ts_ms = int(response.currentTs) if response.currentTs else None
    if response.type == 2:  # market_info
        status_values: dict[str, str] = {}
        market_status_enum = FEED_DESCRIPTOR.enum_types_by_name["MarketStatus"]
        for segment, status_number in response.marketInfo.segmentStatus.items():
            status_values[segment] = market_status_enum.values_by_number.get(status_number).name if status_number in market_status_enum.values_by_number else "UNKNOWN"
        return [{"type": "market_status", "current_ts_ms": current_ts_ms, "segment_status": status_values}]

    feed_type = "initial_feed" if response.type == 0 else "live_feed" if response.type == 1 else "unknown"
    events: list[dict[str, Any]] = []
    for instrument_key, feed in response.feeds.items():
        union = feed.WhichOneof("FeedUnion")
        payload_feed = None
        if union == "ltpc":
            ltpc = feed.ltpc
        elif union == "fullFeed":
            full_union = feed.fullFeed.WhichOneof("FullFeedUnion")
            payload_feed = getattr(feed.fullFeed, full_union) if full_union else None
            ltpc = payload_feed.ltpc if payload_feed is not None and hasattr(payload_feed, "ltpc") else None
        elif union == "firstLevelWithGreeks":
            ltpc = feed.firstLevelWithGreeks.ltpc
        else:
            continue

        event: dict[str, Any] = {
            "type": "market_update",
            "instrument_key": instrument_key,
            "feed_type": feed_type,
            "current_ts_ms": current_ts_ms,
            "ltp": float(ltpc.ltp) if ltpc is not None and math.isfinite(ltpc.ltp) and ltpc.ltp > 0 else None,
            "close_price": float(ltpc.cp) if ltpc is not None and math.isfinite(ltpc.cp) and ltpc.cp > 0 else None,
            "last_trade_time_ms": int(ltpc.ltt) if ltpc is not None and ltpc.ltt > 0 else None,
            "provider_candles": [],
        }
        market_ohlc = payload_feed.marketOHLC if payload_feed is not None and hasattr(payload_feed, "marketOHLC") else None
        if market_ohlc is not None:
            for raw_candle in market_ohlc.ohlc:
                stamp = _epoch_seconds(int(raw_candle.ts))
                values = (float(raw_candle.open), float(raw_candle.high), float(raw_candle.low), float(raw_candle.close))
                if stamp is None or not _valid_ohlc(*values):
                    continue
                volume = int(raw_candle.vol) if has_meaningful_volume and raw_candle.vol >= 0 else None
                event["provider_candles"].append({
                    "interval": raw_candle.interval,
                    "time": stamp,
                    "open": values[0], "high": values[1], "low": values[2], "close": values[3],
                    "volume": volume,
                })
        if event["ltp"] is not None or event["provider_candles"]:
            events.append(event)
    return events
