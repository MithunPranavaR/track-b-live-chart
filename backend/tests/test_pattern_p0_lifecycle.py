"""P0 Unit Tests: Pattern Lifecycle State Machine (confirm, fail before/after confirm, expire, target hit, neutral break, stale intraday)."""
from __future__ import annotations

from datetime import date, timedelta

from app.pattern_event_intel.pattern_engine import (
    Bar,
    PatternDetectionResult,
    evaluate_detection_lifecycle,
)


def _bars_from_ohlc(rows: list[tuple[float, float, float, float, int]], start: date = date(2026, 10, 1)) -> list[Bar]:
    out: list[Bar] = []
    cur = start
    for o, h, l, c, v in rows:
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        out.append(Bar(time=cur.isoformat(), open=o, high=h, low=l, close=c, volume=v))
        cur += timedelta(days=1)
    return out


def _base_det(
    *,
    tf: str = "1D",
    direction: str = "BULLISH",
    det_idx: int = 10,
    trigger: float = 110.0,
    invalidation: float = 100.0,
    target: float | None = 125.0,
    pattern_id: str = "double_bottom_w",
    sid: int = 1,
    family: str = "reversal",
) -> PatternDetectionResult:
    return PatternDetectionResult(
        pattern_id=pattern_id,
        source_pattern_ids=[sid],
        pattern_name="Test Pattern",
        pattern_family=family,
        timeframe=tf,
        state="FORMING",
        direction=direction,
        policy_role="SETUP_CONTEXT_REQUIRES_BREAKOUT_GATES",
        trade_eligibility_impact="SETUP_CONTEXT_ONLY",
        evidence_grade="B",
        quality_score=0.75,
        formation_started_at="2026-10-01",
        formation_ended_at="2026-10-15",
        detected_at="2026-10-15",
        confirmed_at=None,
        trigger_level=trigger,
        invalidation_level=invalidation,
        measured_target=target,
        volume_ratio=1.0,
        pivots=[],
        overlay={},
        tolerances={},
        explanation="Test",
        start_idx=0,
        end_idx=det_idx,
        detected_idx=det_idx,
    )


def test_p0_transition_confirm_on_later_bar_and_volume_recorded():
    # 10 base bars at ~105, det at idx=10 (close 106 < trg 110), bar 12 closes at 112 with 2.5x vol
    rows = [(105, 107, 103, 105, 100_000)] * 10
    rows.append((105, 108, 104, 106, 100_000))  # idx 10: detection bar (FORMING)
    rows.append((106, 109, 105, 108, 110_000))  # idx 11: still FORMING
    rows.append((108, 113, 107, 112, 250_000))  # idx 12: CONFIRMED (close > 110.11)
    rows.append((112, 116, 111, 115, 130_000))  # idx 13: still active CONFIRMED
    bars = _bars_from_ohlc(rows)

    det = evaluate_detection_lifecycle(_base_det(det_idx=10), bars)
    assert det.state == "CONFIRMED"
    assert det.detected_at == bars[10].time
    assert det.confirmed_at == bars[12].time
    assert det.confirmed_at > det.detected_at
    assert det.confirmed_on_detection_bar is False
    assert det.volume_confirmed is not None and det.volume_confirmed >= 2.0
    assert [h["status"] for h in det.status_history] == ["FORMING", "CONFIRMED"]


def test_p0_transition_confirm_on_detection_bar_flagged():
    rows = [(105, 107, 103, 105, 100_000)] * 10
    rows.append((108, 113, 107, 112, 180_000))  # idx 10: close already > 110
    bars = _bars_from_ohlc(rows)

    det = evaluate_detection_lifecycle(_base_det(det_idx=10), bars)
    assert det.state == "CONFIRMED"
    assert det.detected_at == det.confirmed_at == bars[10].time
    assert det.confirmed_on_detection_bar is True


def test_p0_transition_fail_before_confirm():
    rows = [(105, 107, 103, 105, 100_000)] * 10
    rows.append((105, 108, 104, 106, 100_000))  # idx 10: FORMING
    rows.append((104, 105, 98, 99, 140_000))    # idx 11: close 99 < inv 100 -> FAILED
    rows.append((100, 115, 99, 114, 200_000))   # idx 12: rebound does NOT revive terminal FAILED
    bars = _bars_from_ohlc(rows)

    det = evaluate_detection_lifecycle(_base_det(det_idx=10), bars)
    assert det.state == "FAILED"
    assert det.confirmed_at is None
    assert det.failed_at == bars[11].time
    assert [h["status"] for h in det.status_history] == ["FORMING", "FAILED"]


def test_p0_transition_fail_after_confirm():
    rows = [(105, 107, 103, 105, 100_000)] * 10
    rows.append((105, 108, 104, 106, 100_000))  # idx 10: FORMING
    rows.append((108, 113, 107, 112, 200_000))  # idx 11: CONFIRMED
    rows.append((111, 112, 98, 99, 190_000))    # idx 12: close 99 < inv 100 -> FAILED
    bars = _bars_from_ohlc(rows)

    det = evaluate_detection_lifecycle(_base_det(det_idx=10), bars)
    assert det.state == "FAILED"
    assert det.confirmed_at == bars[11].time
    assert det.failed_at == bars[12].time
    assert [h["status"] for h in det.status_history] == ["FORMING", "CONFIRMED", "FAILED"]


def test_p0_transition_bearish_lh_ll_fails_when_close_above_invalidation():
    # Mirrors APOLLOTYRE 1W LH/LL #42: trigger 375, invalidation 435.75, close rallies to 456.80 -> FAILED
    rows = [(410, 420, 395, 405, 100_000)] * 6
    rows.append((400, 415, 385, 395, 100_000))  # idx 6: FORMING (between 375 and 435.75)
    rows.append((420, 460, 418, 456.8, 220_000))  # idx 7: close 456.8 > 435.75 -> FAILED
    bars = _bars_from_ohlc(rows)

    det = evaluate_detection_lifecycle(
        _base_det(tf="1W", direction="BEARISH", det_idx=6, trigger=375.0, invalidation=435.75, target=None, pattern_id="lower_highs_lower_lows", sid=42, family="price_structure"),
        bars,
    )
    assert det.state == "FAILED"
    assert det.failed_at == bars[7].time


def test_p0_transition_target_hit():
    rows = [(105, 107, 103, 105, 100_000)] * 10
    rows.append((105, 108, 104, 106, 100_000))  # idx 10: FORMING
    rows.append((108, 113, 107, 112, 200_000))  # idx 11: CONFIRMED
    rows.append((115, 126, 114, 124, 180_000))  # idx 12: high 126 >= target 125 -> TARGET_HIT
    bars = _bars_from_ohlc(rows)

    det = evaluate_detection_lifecycle(_base_det(det_idx=10, target=125.0), bars)
    assert det.state == "TARGET_HIT"
    assert det.confirmed_at == bars[11].time
    assert det.target_hit_at == bars[12].time
    assert [h["status"] for h in det.status_history] == ["FORMING", "CONFIRMED", "TARGET_HIT"]


def test_p0_transition_expire_forming_and_confirmed_and_stale_intraday():
    # 1. Forming expiry on 1D (max 15 bars)
    rows = [(105, 107, 103, 105, 100_000)] * 28
    bars = _bars_from_ohlc(rows)
    det_f = evaluate_detection_lifecycle(_base_det(tf="1D", det_idx=10), bars)
    assert det_f.state == "EXPIRED"
    assert det_f.expired_at == bars[25].time  # 10 + 15 = 25

    # 2. Confirmed expiry on 1D (max 20 bars since detection)
    rows_c = [(105, 107, 103, 105, 100_000)] * 11
    rows_c.append((108, 113, 107, 112, 200_000))  # idx 11: CONFIRMED
    rows_c.extend([(112, 116, 110, 114, 100_000)] * 22)  # stays below target 125 for > 20 bars
    bars_c = _bars_from_ohlc(rows_c)
    det_c = evaluate_detection_lifecycle(_base_det(tf="1D", det_idx=10, target=125.0), bars_c)
    assert det_c.state == "EXPIRED"
    assert det_c.confirmed_at == bars_c[11].time
    assert det_c.expired_at == bars_c[30].time  # 10 + 20 = 30

    # 3. Stale 15M/1H intraday detection (5 NSE sessions behind scan date) -> EXPIRED
    rows_m = [(410, 416, 408, 412, 50_000)] * 12
    bars_m = _bars_from_ohlc(rows_m, start=date(2026, 12, 4))
    det_15m = evaluate_detection_lifecycle(
        _base_det(tf="15M", det_idx=11, trigger=414.65, invalidation=405.0, target=None),
        bars_m,
        as_of_date=date(2026, 12, 11),
        latest_daily_close=456.8,
        trading_sessions_after_last_bar=5,
    )
    assert det_15m.state == "EXPIRED"
    assert det_15m.expired_at == "2026-12-11"


def test_p0_neutral_coil_confirms_and_inherits_direction():
    rows = [(100, 102, 98, 100, 100_000)] * 10
    rows.append((100, 101, 99, 100, 80_000))   # idx 10: FORMING NEUTRAL
    rows.append((99, 100, 95, 96, 190_000))    # idx 11: breaks below lower 98 -> BEARISH CONFIRMED
    bars = _bars_from_ohlc(rows)

    det = evaluate_detection_lifecycle(
        _base_det(direction="NEUTRAL", det_idx=10, trigger=102.0, invalidation=98.0, target=None, pattern_id="compression_coil", sid=48, family="price_structure"),
        bars,
    )
    assert det.state == "CONFIRMED"
    assert det.direction == "BEARISH"
    assert det.trigger_level == 98.0
    assert det.invalidation_level == 102.0
    assert det.trade_eligibility_impact == "RISK_WARNING_OR_INVALIDATE_LONG"
