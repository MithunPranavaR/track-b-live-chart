"""Package P4 Unit Tests: 1M Monthly Chart-Pattern Detection, Seam Divergence Audit & Multi-Chunk Upstox Provenance."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import httpx

from app.pattern_event_intel.pattern_config import MONTHLY_ELIGIBLE_SIDS, UPSTOX_DB_SEAM_DIVERGENCE_WARN_PCT
from app.pattern_event_intel.pattern_engine import (
    Bar,
    detect_monthly_chart_patterns,
    resample_daily_to_monthly,
)
from app.services.nse_swing.adapters import RawDailyBar, UpstoxMarketDataAdapter


def _monthly_to_daily_bars(monthly_closes: list[float], start_year: int = 2021) -> list[Bar]:
    """Expand monthly target closes into ~20 daily bars per month for realistic monthly resampling tests."""
    out: list[Bar] = []
    yr, mo = start_year, 1
    prev_c = monthly_closes[0]
    for target_c in monthly_closes:
        for day_i in range(1, 21):
            frac = day_i / 20.0
            c = round(prev_c + (target_c - prev_c) * frac, 2)
            o = round(prev_c + (target_c - prev_c) * max(0.0, (day_i - 1) / 20.0), 2)
            hi = round(max(o, c) * 1.004, 2)
            lo = round(min(o, c) * 0.996, 2)
            out.append(Bar(time=f"{yr:04d}-{mo:02d}-{day_i:02d}", open=o, high=hi, low=lo, close=c, volume=200_000))
        prev_c = target_c
        mo += 1
        if mo > 12:
            mo = 1
            yr += 1
    return out


def test_p4_resample_daily_to_monthly_ohlcv_exact():
    bars = [
        Bar(time="2025-01-02", open=100.0, high=105.0, low=98.0, close=102.0, volume=1000),
        Bar(time="2025-01-15", open=102.0, high=112.0, low=99.0, close=110.0, volume=2000),
        Bar(time="2025-01-31", open=110.0, high=111.0, low=104.0, close=108.0, volume=1500),
        Bar(time="2025-02-03", open=108.0, high=115.0, low=106.0, close=114.0, volume=3000),
    ]
    m = resample_daily_to_monthly(bars)
    assert len(m) == 2
    assert m[0].time == "2025-01-31"
    assert m[0].open == 100.0 and m[0].high == 112.0 and m[0].low == 98.0 and m[0].close == 108.0
    assert m[0].volume == 4500
    assert m[1].time == "2025-02-03"
    assert m[1].close == 114.0 and m[1].volume == 3000


def test_p4_monthly_1m_detects_long_base_cup_and_handle_and_excludes_candlesticks():
    # 36-month Cup & Handle: prior base -> 30-month U-cup (135 -> 95 -> 135, 30% depth >= 15% 1M min) + 6-month handle (126)
    u = [round(95.0 + 40.0 * ((i - 14) / 14.0) ** 2, 2) for i in range(30)]
    handle = [132.0, 129.0, 127.0, 126.5, 129.5, 132.5]
    daily = _monthly_to_daily_bars([110.0] * 10 + u + handle, start_year=2022)

    dets, status = detect_monthly_chart_patterns(symbol="SYN_LONG_BASE", daily_bars=daily)
    assert status["bars_available"] == 46
    assert any(d.source_pattern_ids[0] == 26 and d.timeframe == "1M" for d in dets), (
        f"Expected 1M Cup & Handle on 36-month base; got {[(d.source_pattern_ids, d.pattern_name, d.state) for d in dets]}"
    )
    # Strictly chart-pattern family ONLY — NEVER candlesticks, harmonics, or inside/outside bars on 1M
    for d in dets:
        assert d.timeframe == "1M"
        assert d.pattern_family != "candlestick"
        assert d.pattern_family != "harmonic"
        assert d.source_pattern_ids[0] in MONTHLY_ELIGIBLE_SIDS


def test_p4_upstox_v3_multi_chunk_audit_merges_and_deduplicates():
    # Mock a 2-chunk Upstox V3 daily response spanning 2020..2026 with intentional boundary duplicate
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(200, json={
                "status": "success",
                "data": {
                    "candles": [
                        ["2025-12-01T00:00:00+05:30", 450, 455, 448, 452, 100000, 0],
                        ["2023-06-01T00:00:00+05:30", 380, 385, 378, 382, 90000, 0],
                    ]
                },
            })
        return httpx.Response(200, json={
            "status": "success",
            "data": {
                "candles": [
                    ["2023-06-01T00:00:00+05:30", 380, 385, 378, 382, 90000, 0],  # intentional duplicate
                    ["2020-01-10T00:00:00+05:30", 160, 165, 158, 162, 80000, 0],
                ]
            },
        })

    adapter = UpstoxMarketDataAdapter(access_token="dummy", transport=httpx.MockTransport(handler))
    bars, audit = adapter.get_daily_candles_with_audit("NSE_EQ|INE438A01022", date(2020, 1, 1), date(2025, 12, 1))
    assert audit["total_chunks"] == 2
    assert audit["total_raw_returned"] == 4
    assert audit["total_unique_candles"] == 3
    assert audit["total_duplicates_dropped"] == 1
    assert audit["earliest_date"] == "2020-01-10"
    assert audit["latest_date"] == "2025-12-01"
    assert [b.trade_date.isoformat() for b in bars] == ["2020-01-10", "2023-06-01", "2025-12-01"]


def test_p4_seam_audit_flags_and_adjusts_divergence_above_half_percent():
    from app.pattern_event_intel.api import _DEEP_HISTORY_CACHE, _load_deep_daily_history_with_seam_audit

    class _FakeInst:
        id = "test-seam-inst-1"
        provider_instrument_key = "NSE_EQ|TESTSEAM"

    # Simulated DB adjusted bars starting 2023-11-10 around ₹200 (after a 2:1 split adjustment)
    db_rows = [
        (date(2023, 11, 10), 200.0, 204.0, 198.0, 202.0, 200.0, 204.0, 198.0, 202.0, 100000),
        (date(2023, 11, 13), 202.0, 206.0, 201.0, 204.0, 202.0, 206.0, 201.0, 204.0, 110000),
    ]

    class _FakeRes:
        def all(self):
            return db_rows

    class _FakeSession:
        def execute(self, *args, **kwargs):
            return _FakeRes()

    # Upstox returns unadjusted 2x prices (~₹404 on overlap, ~₹390 pre-DB) -> 100% divergence (> 0.50%)!
    fake_upstox_bars = [
        RawDailyBar(date(2023, 11, 8), Decimal("388"), Decimal("394"), Decimal("386"), Decimal("390"), 90000, Decimal("0"), None, "ADJUSTED", "upstox_v3_daily", None, "h0"),
        RawDailyBar(date(2023, 11, 10), Decimal("400"), Decimal("408"), Decimal("396"), Decimal("404"), 100000, Decimal("0"), None, "ADJUSTED", "upstox_v3_daily", None, "h1"),
        RawDailyBar(date(2023, 11, 13), Decimal("404"), Decimal("412"), Decimal("402"), Decimal("408"), 110000, Decimal("0"), None, "ADJUSTED", "upstox_v3_daily", None, "h2"),
    ]
    _DEEP_HISTORY_CACHE.clear()
    with patch.object(UpstoxMarketDataAdapter, "configured", True), patch.object(
        UpstoxMarketDataAdapter,
        "get_daily_candles_with_audit",
        return_value=(fake_upstox_bars, {"total_chunks": 1, "total_unique_candles": 3, "total_duplicates_dropped": 0, "chunks": []}),
    ):
        res = _load_deep_daily_history_with_seam_audit(_FakeSession(), _FakeInst(), date(2023, 11, 13), include_upstox=True)

    seam = res["seam_audit"]
    assert seam["overlap_days"] == 2
    assert seam["max_divergence_pct"] > UPSTOX_DB_SEAM_DIVERGENCE_WARN_PCT
    assert seam["seam_status"] == "RATIO_ADJUSTED_AND_FLAGGED"
    assert seam["adjusted_pre_db_bars"] is True
    assert seam["seam_warning"] is not None
    # Pre-DB 2023-11-08 bar scaled cleanly by 0.5x (390 -> 195.0) to eliminate the 2:1 cliff!
    assert abs(res["by_date"]["2023-11-08"]["close"] - 195.0) < 0.05
    _DEEP_HISTORY_CACHE.clear()
