"""Seeded deterministic golden fixtures for ALL 72 chart pattern catalogue entries (P3).

Each source_pattern_id (1..72) has:
- positive_bars: synthetic OHLCV series that genuinely exhibits the pattern geometry/candles.
- neg_random_walk: seeded GBM random walk that does not fire that pattern.
- neg_near_miss: adversarial near-miss geometry (e.g., W/M/H&S/Diamond/Rounding without prior opposite trend;
  flat highs + falling lows tested against Descending Triangle; 0.3% tiny range bar tested against Outside Bar;
  Fibonacci ratio off by >6% tested against Harmonics; corp_action_flag=True tested against Islands/Kicker/Tasuki).

ZERO ATR anywhere. Pure price-based synthetic geometry.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable

from app.pattern_event_intel.catalogues import load_pattern_catalogue_72
from app.pattern_event_intel.pattern_engine import Bar


@dataclass(frozen=True)
class PatternFixtureSpec:
    source_pattern_id: int
    pattern_name: str
    pattern_family: str
    timeframe: str
    expected_direction: str
    positive_bars: list[Bar]
    neg_random_walk: list[Bar]
    neg_near_miss: list[Bar]
    near_miss_reason: str


def _next_wd(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _bars_from_closes(
    closes: list[float],
    *,
    spread_pct: float = 0.002,
    start: date = date(2025, 1, 2),
    vol_base: int = 100_000,
    last_vol: int | None = None,
) -> list[Bar]:
    out: list[Bar] = []
    cur = start
    n = len(closes)
    for i, c in enumerate(closes):
        cur = _next_wd(cur)
        o = closes[i - 1] if i > 0 else c
        hi = max(o, c) * (1.0 + spread_pct)
        lo = min(o, c) * (1.0 - spread_pct)
        vol = last_vol if (last_vol is not None and i == n - 1) else vol_base
        out.append(Bar(time=cur.isoformat(), open=round(o, 2), high=round(hi, 2), low=round(lo, 2), close=round(c, 2), volume=vol))
        cur += timedelta(days=1)
    return out


def _interp_waypoints(waypoints: list[tuple[int, float]]) -> list[float]:
    """Piecewise linear interpolation between (bar_index, price) waypoints."""
    waypoints = sorted(waypoints, key=lambda x: x[0])
    total = waypoints[-1][0] + 1
    out = [0.0] * total
    for (i0, p0), (i1, p1) in zip(waypoints, waypoints[1:]):
        span = max(1, i1 - i0)
        for k in range(i0, i1 + 1):
            frac = (k - i0) / span
            out[k] = round(p0 + (p1 - p0) * frac, 3)
    return out


def make_random_walk_bars(seed: int, n_bars: int = 75, sigma: float = 0.008) -> list[Bar]:
    """Seeded calm GBM random walk (low-volatility driftless noise) for negative testing."""
    rng = random.Random(seed)
    px = 100.0
    cur = date(2024, 6, 3)
    out: list[Bar] = []
    for _ in range(n_bars):
        cur = _next_wd(cur)
        o = px
        c = px * math.exp(rng.gauss(0.0, sigma))
        hi = max(o, c) * (1.0 + abs(rng.gauss(0.0, sigma * 0.25)))
        lo = min(o, c) * (1.0 - abs(rng.gauss(0.0, sigma * 0.25)))
        out.append(Bar(time=cur.isoformat(), open=round(o, 2), high=round(hi, 2), low=round(lo, 2), close=round(c, 2), volume=100_000))
        px = max(10.0, c)
        cur += timedelta(days=1)
    return out


def _append_bars(base: list[Bar], specs: list[tuple[float, float, float, float, int, bool]]) -> list[Bar]:
    out = list(base)
    cur = date.fromisoformat(base[-1].time) + timedelta(days=1)
    for o, h, l, c, v, ca in specs:
        cur = _next_wd(cur)
        out.append(Bar(time=cur.isoformat(), open=o, high=h, low=l, close=c, volume=v, corp_action_flag=ca))
        cur += timedelta(days=1)
    return out


def _harmonic_bars(pts: list[tuple[int, float]]) -> list[Bar]:
    """Generate clean exact pivot sequence ending 3 bars past final point D so D is confirmed without forming a new pivot."""
    seq = _interp_waypoints(pts)
    last_px = seq[-1]
    prev_px = seq[-2]
    # Rebound slightly (2% — below 3% 1D zigzag reversal threshold!) so D is a confirmed local fractal without adding another zigzag pivot
    step = 0.006 * last_px * (1.0 if last_px < prev_px else -1.0)
    seq.extend([round(last_px + step, 3), round(last_px + 2 * step, 3), round(last_px + 2.5 * step, 3)])
    return _bars_from_closes(seq, spread_pct=0.0005)


def _build_fixture_for_sid(sid: int) -> tuple[str, str, list[Bar], list[Bar], str]:
    """Return (timeframe, expected_direction, positive_bars, near_miss_bars, near_miss_reason) for SID 1..72."""
    # Calm neutral base for candle/event patterns (oscillates ~0.1%, zero patterns)
    flat_base = _bars_from_closes([100.0 + (0.05 if i % 2 else -0.05) for i in range(32)], spread_pct=0.001)
    down_base = _bars_from_closes([118.0 - i * 0.55 for i in range(32)], spread_pct=0.001)
    up_base = _bars_from_closes([82.0 + i * 0.55 for i in range(32)], spread_pct=0.001)

    # ---- REVERSALS (1..16) ----
    if sid == 1:  # Double Bottom (W)
        pos = _bars_from_closes(_interp_waypoints([(0, 145), (14, 100), (22, 114), (30, 100.8), (34, 110)]))
        nm = _bars_from_closes(_interp_waypoints([(0, 95), (14, 100), (22, 114), (30, 100.8), (34, 110)]))  # NO prior downtrend!
        return "1D", "BULLISH", pos, nm, "Double Bottom (W) with no prior downtrend must be rejected"

    if sid == 2:  # Inverse Head and Shoulders
        pos = _bars_from_closes(_interp_waypoints([(0, 155), (12, 106), (16, 118), (21, 95), (26, 118), (31, 106.5), (34, 112)]))
        nm = _bars_from_closes(_interp_waypoints([(0, 96), (12, 106), (16, 118), (21, 95), (26, 118), (31, 106.5), (34, 112)]))
        return "1D", "BULLISH", pos, nm, "Inverse H&S with no prior downtrend must be rejected"

    if sid == 3:  # Triple Bottom
        pos = _bars_from_closes(_interp_waypoints([(0, 150), (12, 100), (16, 114), (20, 100.5), (24, 114.2), (28, 100.3), (32, 108)]))
        nm = _bars_from_closes(_interp_waypoints([(0, 95), (12, 100), (16, 114), (20, 100.5), (24, 114.2), (28, 100.3), (32, 108)]))
        return "1D", "BULLISH", pos, nm, "Triple Bottom without prior downtrend must be rejected"

    if sid == 4:  # Rounding Bottom (no handle pullback -> SID 4)
        prior = _interp_waypoints([(0, 175), (24, 126)])
        # Smooth 45-bar U-curve ending cleanly at rim with zero handle drop
        u = [round(100.0 + 25.0 * ((i - 22) / 22.0) ** 2, 2) for i in range(45)]
        pos = _bars_from_closes(prior[:-1] + u, spread_pct=0.001)
        nm = _bars_from_closes([125.0] * 24 + u, spread_pct=0.001)  # No prior downtrend!
        return "1D", "BULLISH", pos, nm, "Rounding Bottom without prior downtrend must be rejected"

    if sid == 5:  # Falling Wedge (swings >= 5% so 1D 3% zigzag captures all 3H+3L; u_drift/h <= -0.5, l_drift/h <= -0.5, converging)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 210), (12, 150), (16, 130), (20, 138), (24, 120), (28, 126), (32, 110), (35, 115),
        ]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 100), (12, 150), (16, 130), (20, 138), (24, 120), (28, 126), (32, 110), (35, 115),
        ]), spread_pct=0.001)  # Prior UPTREND instead of downtrend!
        return "1D", "BULLISH", pos, nm, "Falling Wedge without prior downtrend must be rejected"

    if sid == 6:  # Diamond Bottom
        # Prior downtrend 170 -> 115, then expanding to 132/98 in middle, contracting back to 118/110
        pos = _bars_from_closes(_interp_waypoints([
            (0, 175), (14, 115), (17, 121), (20, 109), (24, 132), (28, 98), (32, 121), (36, 111), (39, 116),
        ]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 114), (14, 115), (17, 121), (20, 109), (24, 132), (28, 98), (32, 121), (36, 111), (39, 116),
        ]), spread_pct=0.001)  # Flat prior — no downtrend!
        return "1D", "BULLISH", pos, nm, "Diamond Bottom without prior downtrend must be rejected"

    if sid == 7:  # Island Bottom Reversal
        pos = _append_bars(flat_base, [
            (101.0, 102.0, 99.5, 100.0, 100_000, False),
            (93.0, 94.0, 91.5, 92.5, 150_000, False),
            (92.5, 94.2, 91.8, 93.2, 130_000, False),
            (93.0, 94.5, 92.0, 93.8, 140_000, False),
            (100.5, 103.0, 99.8, 102.2, 220_000, False),
        ])
        nm = _append_bars(flat_base, [
            (101.0, 102.0, 99.5, 100.0, 100_000, False),
            (93.0, 94.0, 91.5, 92.5, 150_000, False),
            (92.5, 94.2, 91.8, 93.2, 130_000, False),
            (93.0, 94.5, 92.0, 93.8, 140_000, False),
            (100.5, 103.0, 99.8, 102.2, 220_000, True),  # Corporate-action gap MUST be suppressed!
        ])
        return "1D", "BULLISH", pos, nm, "Island Bottom on corporate-action gap must be suppressed"

    if sid == 8:  # Bump-and-Run Reversal (bullish)
        lead = [round(130.0 - 0.8 * i, 2) for i in range(15)]  # 130 -> 118.8 (slope -0.8)
        bump = [round(118.0 - 2.6 * i, 2) for i in range(1, 11)]  # 115.4 -> 92.0 (slope -2.6 > 2x lead!)
        # Lead TL at idx 28 = 130 - 0.8*28 = 107.6; at idx 29 = 106.8
        rec = [96.0, 100.0, 104.0, 106.5, 109.5]
        pos = _bars_from_closes([132.0] * 6 + lead + bump + rec, spread_pct=0.001)
        nm = _bars_from_closes([100.0] * 36, spread_pct=0.001)
        return "1D", "BULLISH", pos, nm, "Flat sequence without lead/bump slope acceleration must not fire Bump-and-Run"

    if sid == 9:  # Double Top (M)
        pos = _bars_from_closes(_interp_waypoints([(0, 72), (14, 120), (22, 106), (30, 119.3), (34, 112)]))
        nm = _bars_from_closes(_interp_waypoints([(0, 125), (14, 120), (22, 106), (30, 119.3), (34, 112)]))  # NO prior uptrend!
        return "1D", "BEARISH", pos, nm, "Double Top (M) without prior uptrend must be rejected"

    if sid == 10:  # Head and Shoulders
        pos = _bars_from_closes(_interp_waypoints([(0, 70), (12, 116), (16, 104), (21, 128), (26, 104), (31, 115.5), (34, 110)]))
        nm = _bars_from_closes(_interp_waypoints([(0, 125), (12, 116), (16, 104), (21, 128), (26, 104), (31, 115.5), (34, 110)]))
        return "1D", "BEARISH", pos, nm, "Head & Shoulders without prior uptrend must be rejected"

    if sid == 11:  # Triple Top
        pos = _bars_from_closes(_interp_waypoints([(0, 72), (12, 120), (16, 106), (20, 119.4), (24, 105.8), (28, 119.7), (32, 112)]))
        nm = _bars_from_closes(_interp_waypoints([(0, 125), (12, 120), (16, 106), (20, 119.4), (24, 105.8), (28, 119.7), (32, 112)]))
        return "1D", "BEARISH", pos, nm, "Triple Top without prior uptrend must be rejected"

    if sid == 12:  # Rounding Top (no inverse-handle rally -> SID 12)
        prior = _interp_waypoints([(0, 65), (24, 99)])
        dome = [round(125.0 - 25.0 * ((i - 22) / 22.0) ** 2, 2) for i in range(45)]
        pos = _bars_from_closes(prior[:-1] + dome, spread_pct=0.001)
        nm = _bars_from_closes([100.0] * 24 + dome, spread_pct=0.001)
        return "1D", "BEARISH", pos, nm, "Rounding Top without prior uptrend must be rejected"

    if sid == 13:  # Rising Wedge (exact bullish-trend mirror of SID 5; swings >= 5%, both rails sloped up >= 0.5*h & converging)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 55), (12, 100), (16, 120), (20, 112), (24, 130), (28, 124), (32, 140), (35, 135),
        ]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 180), (12, 100), (16, 120), (20, 112), (24, 130), (28, 124), (32, 140), (35, 135),
        ]), spread_pct=0.001)
        return "1D", "BEARISH", pos, nm, "Rising Wedge without prior uptrend must be rejected"

    if sid == 14:  # Diamond Top
        pos = _bars_from_closes(_interp_waypoints([
            (0, 65), (14, 115), (17, 121), (20, 109), (24, 132), (28, 98), (32, 121), (36, 111), (39, 116),
        ]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 116), (14, 115), (17, 121), (20, 109), (24, 132), (28, 98), (32, 121), (36, 111), (39, 116),
        ]), spread_pct=0.001)
        return "1D", "BEARISH", pos, nm, "Diamond Top without prior uptrend must be rejected"

    if sid == 15:  # Island Top Reversal
        pos = _append_bars(flat_base, [
            (99.0, 100.5, 98.5, 100.0, 100_000, False),
            (107.0, 109.0, 106.0, 108.0, 150_000, False),
            (107.5, 108.8, 106.2, 107.0, 130_000, False),
            (107.2, 108.5, 105.8, 106.5, 140_000, False),
            (99.5, 100.2, 97.0, 97.8, 220_000, False),
        ])
        nm = _append_bars(flat_base, [
            (99.0, 100.5, 98.5, 100.0, 100_000, False),
            (107.0, 109.0, 106.0, 108.0, 150_000, False),
            (107.5, 108.8, 106.2, 107.0, 130_000, False),
            (107.2, 108.5, 105.8, 106.5, 140_000, False),
            (99.5, 100.2, 97.0, 97.8, 220_000, True),
        ])
        return "1D", "BEARISH", pos, nm, "Island Top on corporate-action gap must be suppressed"

    if sid == 16:  # Bump-and-Run Reversal (bearish)
        lead = [round(100.0 + 0.8 * i, 2) for i in range(15)]  # 100 -> 111.2
        bump = [round(112.0 + 2.6 * i, 2) for i in range(1, 11)]  # 114.6 -> 138.0
        # Lead TL at idx 28 = 122.4; idx 29 = 123.2
        rec = [133.0, 129.0, 125.0, 123.0, 120.5]
        pos = _bars_from_closes([98.0] * 6 + lead + bump + rec, spread_pct=0.001)
        nm = _bars_from_closes([100.0] * 36, spread_pct=0.001)
        return "1D", "BEARISH", pos, nm, "Flat sequence without bullish lead/bump must not fire Bearish Bump-and-Run"

    # ---- CONTINUATION (17..32) ----
    if sid == 17:  # Bull Flag
        pre = [100.0] * 18
        pole = [101.5, 103.5, 105.8, 108.0, 110.2, 112.5, 114.8, 117.0]  # +17% clean 8-bar impulse
        flag = [116.8, 115.2, 116.5, 114.8, 116.2, 114.5]  # 6-bar parallel tight channel (width ~2%, retrace 15%)
        pos = _bars_from_closes(pre + pole + flag, spread_pct=0.001)
        nm = _bars_from_closes(pre + [100.5] * 8 + flag, spread_pct=0.001)  # No flagpole!
        return "1D", "BULLISH", pos, nm, "Bull Flag without >=10% impulse flagpole must be rejected"

    if sid == 18:  # Bear Flag
        pre = [120.0] * 18
        pole = [118.0, 115.5, 113.0, 110.5, 108.0, 105.5, 103.0, 100.5]  # -16.2% clean 8-bar impulse
        flag = [100.8, 102.4, 101.0, 102.5, 101.2, 102.6]
        pos = _bars_from_closes(pre + pole + flag, spread_pct=0.001)
        nm = _bars_from_closes(pre + [119.5] * 8 + flag, spread_pct=0.001)
        return "1D", "BEARISH", pos, nm, "Bear Flag without bearish impulse flagpole must be rejected"

    if sid == 19:  # Bull Pennant
        pre = [100.0] * 18
        pole = [101.5, 103.8, 106.0, 108.5, 111.0, 113.5, 115.8, 118.0]
        # 9-bar converging pennant: 1st half range 114.5..117.8 (3.3), 2nd half range 115.8..116.6 (0.8 < 0.65*3.3)
        pen = [117.8, 114.5, 117.4, 115.0, 116.6, 115.8, 116.3, 116.0, 116.1]
        pos = _bars_from_closes(pre + pole + pen, spread_pct=0.0005)
        pen_flat = [101.5, 98.8, 101.2, 99.1, 100.4, 99.8, 100.2, 99.9, 100.0]
        nm = _bars_from_closes(pre + [100.0] * 8 + pen_flat, spread_pct=0.0005)
        return "1D", "BULLISH", pos, nm, "Bull Pennant without flagpole must be rejected"

    if sid == 20:  # Bear Pennant
        pre = [120.0] * 18
        pole = [118.0, 115.5, 113.0, 110.2, 107.5, 105.0, 102.5, 100.0]
        pen = [100.2, 103.5, 100.6, 103.0, 101.4, 102.2, 101.6, 102.0, 101.9]
        pos = _bars_from_closes(pre + pole + pen, spread_pct=0.0005)
        pen_flat = [118.5, 121.2, 118.8, 120.9, 119.6, 120.2, 119.8, 120.1, 120.0]
        nm = _bars_from_closes(pre + [120.0] * 8 + pen_flat, spread_pct=0.0005)
        return "1D", "BEARISH", pos, nm, "Bear Pennant without bearish flagpole must be rejected"

    if sid == 21:  # Ascending Triangle (flat upper 120 + rising lower 102 -> 114)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 100), (6, 120.0), (11, 102.0), (16, 120.2), (21, 108.0), (26, 119.9), (31, 113.5), (34, 116.5),
        ]), spread_pct=0.001)
        # Near miss: rising highs + flat lows (diverging/broadening, NOT Ascending Triangle)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 100), (6, 108.0), (11, 100.0), (16, 115.0), (21, 100.1), (26, 123.0), (31, 99.9), (34, 110.0),
        ]), spread_pct=0.001)
        return "1D", "BULLISH", pos, nm, "Flat lows + rising highs must NOT classify as Ascending Triangle"

    if sid == 22:  # Descending Triangle (flat lower 100 + falling upper 120 -> 107)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 125), (6, 100.0), (11, 120.0), (16, 100.2), (21, 113.5), (26, 99.9), (31, 107.0), (34, 103.0),
        ]), spread_pct=0.001)
        # CRITICAL P3 APOLLOTYRE adversarial near-miss: flat highs (438.4 -> 435.8) + falling lows (386.3 -> 375.0)!
        nm = _bars_from_closes(_interp_waypoints([
            (0, 400), (6, 438.4), (11, 395.0), (16, 437.0), (21, 386.3), (26, 435.8), (31, 375.0), (34, 410.0),
        ]), spread_pct=0.001)
        return "1D", "BEARISH", pos, nm, "Flat highs + falling lows (APOLLOTYRE bug) must NEVER classify as Descending Triangle"

    if sid == 23:  # Symmetrical Triangle (falling upper 126->114, rising lower 98->110, non-crossing)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 105), (5, 126.0), (10, 98.0), (15, 120.0), (20, 104.0), (25, 115.0), (30, 109.0), (33, 112.0),
        ]), spread_pct=0.001)
        # Near miss: parallel horizontal rectangle (NOT symmetrical triangle)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 105), (5, 115.0), (10, 100.0), (15, 115.0), (20, 100.0), (25, 115.0), (30, 100.0), (33, 107.0),
        ]), spread_pct=0.001)
        return "1D", "NEUTRAL", pos, nm, "Parallel horizontal box must not classify as Symmetrical Triangle"

    if sid == 24:  # Bullish Rectangle (prior uptrend + horizontal box 100..108)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 82), (8, 108.0), (13, 100.0), (18, 108.1), (23, 100.2), (28, 107.9), (33, 100.1), (36, 105.0),
        ]), spread_pct=0.001)
        # Near miss: tiny 2% box (below 4% 1D min height)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 82), (8, 102.0), (13, 100.0), (18, 102.0), (23, 100.0), (28, 102.0), (33, 100.0), (36, 101.0),
        ]), spread_pct=0.001)
        return "1D", "BULLISH", pos, nm, "2% box below 4% 1D min height must not fire Bullish Rectangle"

    if sid == 25:  # Bearish Rectangle (prior downtrend + horizontal box 100..107 + breakdown below 100)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 130), (8, 100.2), (12, 107.0), (16, 100.3), (20, 107.1), (24, 100.1), (28, 106.9), (32, 100.2), (35, 96.0),
        ]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 130), (8, 100.2), (12, 102.5), (16, 100.3), (20, 102.5), (24, 100.1), (28, 102.5), (32, 100.2), (35, 98.5),
        ]), spread_pct=0.001)
        return "1D", "BEARISH", pos, nm, "2.5% box below 4% 1D min height must not fire Bearish Rectangle"

    if sid == 26:  # Cup and Handle (U-cup 125->100->125 + 6-bar handle retracing 20% to 120)
        u = [round(100.0 + 25.0 * ((i - 19) / 19.0) ** 2, 2) for i in range(39)]
        handle = [123.5, 122.0, 120.5, 120.0, 121.5, 123.0]
        pos = _bars_from_closes([110.0] * 10 + u + handle, spread_pct=0.001)
        # Near miss: ultra-shallow 2% cup (below 8% min cup depth)
        shallow = [round(100.0 + 2.0 * ((i - 19) / 19.0) ** 2, 2) for i in range(39)]
        nm = _bars_from_closes([100.0] * 10 + shallow + [101.6] * 6, spread_pct=0.001)
        return "1D", "BULLISH", pos, nm, "Shallow 2% dip must not fire Cup & Handle"

    if sid == 27:  # Inverse Cup and Handle (dome 100->125->100 + 6-bar upward handle to 105)
        dome = [round(125.0 - 25.0 * ((i - 19) / 19.0) ** 2, 2) for i in range(39)]
        handle = [101.5, 103.0, 104.5, 105.0, 103.5, 102.0]
        pos = _bars_from_closes([115.0] * 10 + dome + handle, spread_pct=0.001)
        shallow = [round(102.0 - 2.0 * ((i - 19) / 19.0) ** 2, 2) for i in range(39)]
        nm = _bars_from_closes([100.0] * 10 + shallow + [100.4] * 6, spread_pct=0.001)
        return "1D", "BEARISH", pos, nm, "Shallow 2% bump must not fire Inverse Cup & Handle"

    if sid == 28:  # Ascending Channel (3+ rising highs + 3+ rising lows, swings >= 5%, parallel, >=5 touches)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 94), (4, 100.0), (8, 112.0), (12, 106.0), (16, 118.0), (20, 112.0), (24, 124.0), (28, 118.0), (32, 130.0), (35, 124.0),
        ]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 140), (4, 134.0), (8, 122.0), (12, 128.0), (16, 116.0), (20, 122.0), (24, 110.0), (28, 116.0), (32, 104.0), (35, 110.0),
        ]), spread_pct=0.001)
        return "1D", "BULLISH", pos, nm, "Falling parallel channel must not classify as Ascending Channel"

    if sid == 29:  # Descending Channel (3+ falling highs + 3+ falling lows, swings >= 5%, parallel, >=5 touches)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 140), (4, 134.0), (8, 122.0), (12, 128.0), (16, 116.0), (20, 122.0), (24, 110.0), (28, 116.0), (32, 104.0), (35, 110.0),
        ]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 94), (4, 100.0), (8, 112.0), (12, 106.0), (16, 118.0), (20, 112.0), (24, 124.0), (28, 118.0), (32, 130.0), (35, 124.0),
        ]), spread_pct=0.001)
        return "1D", "BEARISH", pos, nm, "Rising parallel channel must not classify as Descending Channel"

    if sid == 30:  # Horizontal Channel (prior downtrend + box 100..108, price still inside box -> SID 30 NEUTRAL)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 128), (8, 100.0), (13, 108.0), (18, 100.1), (23, 107.9), (28, 100.2), (33, 108.0), (36, 104.0),
        ]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 95), (5, 126.0), (10, 98.0), (15, 120.0), (20, 104.0), (25, 115.0), (30, 109.0), (33, 112.0),
        ]), spread_pct=0.001)
        return "1D", "NEUTRAL", pos, nm, "Converging Symmetrical Triangle must not classify as Horizontal Channel"

    if sid == 31:  # Rising Three Methods (also canonicalizes [31, 71])
        pos = _append_bars(flat_base, [
            (100.0, 108.5, 99.5, 108.0, 200_000, False),
            (107.0, 107.5, 104.5, 105.0, 90_000, False),
            (105.2, 106.0, 103.2, 103.8, 85_000, False),
            (104.0, 104.8, 102.0, 102.5, 80_000, False),
            (103.0, 111.0, 102.8, 110.5, 250_000, False),
        ])
        nm = _append_bars(flat_base, [
            (100.0, 108.5, 99.5, 108.0, 200_000, False),
            (107.0, 107.5, 104.5, 105.0, 90_000, False),
            (105.2, 106.0, 96.0, 97.0, 85_000, False),  # Breaks below b0.low!
            (98.0, 104.8, 97.5, 102.5, 80_000, False),
            (103.0, 111.0, 102.8, 110.5, 250_000, False),
        ])
        return "1D", "BULLISH", pos, nm, "Middle bars breaching mother bar low must not fire Rising Three Methods"

    if sid == 32:  # Falling Three Methods (canonicalizes [32, 71])
        pos = _append_bars(flat_base, [
            (110.0, 110.5, 102.0, 102.5, 200_000, False),
            (103.5, 105.5, 103.0, 105.0, 90_000, False),
            (104.8, 107.0, 104.5, 106.5, 85_000, False),
            (106.0, 108.5, 105.5, 108.0, 80_000, False),
            (107.5, 108.0, 99.0, 99.5, 240_000, False),
        ])
        nm = _append_bars(flat_base, [
            (110.0, 110.5, 102.0, 102.5, 200_000, False),
            (103.5, 113.0, 103.0, 112.0, 90_000, False),  # Breaks above b0.high!
            (104.8, 107.0, 104.5, 106.5, 85_000, False),
            (106.0, 108.5, 105.5, 108.0, 80_000, False),
            (107.5, 108.0, 99.0, 99.5, 240_000, False),
        ])
        return "1D", "BEARISH", pos, nm, "Middle bar breaching mother high must not fire Falling Three Methods"

    # ---- PRICE STRUCTURE (33..48) ----
    if sid == 33:  # Broadening Formation (NEUTRAL, flat prior, modest expansion 1.35x: flat upper + falling lower or mild div)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 108), (8, 108), (12, 115.0), (16, 104.0), (20, 115.5), (24, 98.0), (28, 115.2), (32, 91.0), (35, 102.0),
        ]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 108), (8, 126.0), (13, 98.0), (18, 120.0), (23, 104.0), (28, 115.0), (33, 109.0), (36, 112.0),
        ]), spread_pct=0.001)
        return "1D", "NEUTRAL", pos, nm, "Converging triangle must not fire Broadening Formation"

    if sid == 34:  # Broadening Top (prior uptrend + expanding flat highs / falling lows -> BEARISH)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 72), (12, 115.0), (16, 104.0), (20, 115.5), (24, 98.0), (28, 115.2), (32, 91.0), (35, 102.0),
        ]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 110), (12, 126.0), (16, 98.0), (20, 120.0), (24, 104.0), (28, 115.0), (32, 109.0), (35, 112.0),
        ]), spread_pct=0.001)
        return "1D", "BEARISH", pos, nm, "Converging triangle must not fire Broadening Top"

    if sid == 35:  # Broadening Bottom (prior downtrend + expanding rising highs / flat lows -> BULLISH)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 150), (12, 100.0), (16, 111.0), (20, 99.8), (24, 118.0), (28, 100.1), (32, 125.0), (35, 113.0),
        ]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 150), (12, 100.0), (16, 120.0), (20, 100.2), (24, 113.5), (28, 99.9), (32, 107.0), (35, 103.0),
        ]), spread_pct=0.001)
        return "1D", "BULLISH", pos, nm, "Converging Descending Triangle must not fire Broadening Bottom"

    if sid == 36:  # Megaphone Pattern (w_e >= 1.55 * w_s, BOTH upper rising & lower falling)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 105), (8, 105), (12, 110.0), (16, 102.0), (20, 118.0), (24, 96.0), (28, 126.0), (32, 88.0), (35, 106.0),
        ]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 105), (8, 105), (12, 115.0), (16, 100.0), (20, 115.0), (24, 100.0), (28, 115.0), (32, 100.0), (35, 107.0),
        ]), spread_pct=0.001)
        return "1D", "NEUTRAL", pos, nm, "Horizontal rectangle must not fire Megaphone Pattern"

    if sid == 37:  # Wedge Breakout (Falling Wedge + final bar closes above upper_ref ~120)
        pos = _bars_from_closes(_interp_waypoints([
            (0, 210), (12, 150), (16, 130), (20, 138), (24, 120), (28, 126), (32, 110), (34, 115), (35, 126.5),
        ]), spread_pct=0.001)
        # Near miss: stays inside wedge (no upside breakout)
        nm = _bars_from_closes(_interp_waypoints([
            (0, 210), (12, 150), (16, 130), (20, 138), (24, 120), (28, 126), (32, 110), (35, 114.0),
        ]), spread_pct=0.001)
        return "1D", "BULLISH", pos, nm, "Falling Wedge without upside close above upper boundary must not fire Wedge Breakout"

    if sid == 38:  # V-Bottom
        pre = [115.0] * 18
        v = [115.0, 111.0, 106.0, 102.0, 98.0, 94.0, 97.0, 101.0, 104.0, 106.0, 108.0, 109.5, 110.0, 112.8]
        pos = _bars_from_closes(pre + v, spread_pct=0.001)
        nm = _bars_from_closes(pre + [115.0, 114.2, 113.5, 113.0, 112.8, 113.2, 113.6, 114.0, 114.2, 114.4, 114.5, 114.6, 114.7, 114.9], spread_pct=0.001)
        return "1D", "BULLISH", pos, nm, "Tiny 2% dip must not fire V-Bottom"

    if sid == 39:  # Inverted V-Top
        pre = [95.0] * 18
        iv = [95.0, 99.0, 104.0, 108.0, 112.0, 116.0, 113.0, 109.0, 106.0, 104.0, 102.0, 100.5, 100.0, 97.2]
        pos = _bars_from_closes(pre + iv, spread_pct=0.001)
        nm = _bars_from_closes(pre + [95.0, 95.8, 96.5, 97.0, 97.2, 96.8, 96.4, 96.0, 95.8, 95.6, 95.5, 95.4, 95.3, 95.1], spread_pct=0.001)
        return "1D", "BEARISH", pos, nm, "Tiny 2% bump must not fire Inverted V-Top"

    if sid == 40:  # 1-2-3 Reversal (prior downtrend + L1 -> H2 -> higher-low L3)
        pos = _bars_from_closes(_interp_waypoints([(0, 140), (14, 100), (20, 114), (26, 105), (30, 110)]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([(0, 95), (14, 100), (20, 114), (26, 105), (30, 110)]), spread_pct=0.001)
        return "1D", "BULLISH", pos, nm, "1-2-3 Reversal without prior downtrend must be rejected"

    if sid == 41:  # Higher Highs and Higher Lows
        pos = _bars_from_closes(_interp_waypoints([(0, 95), (6, 100), (11, 110), (16, 105), (21, 118), (26, 112), (29, 116)]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([(0, 125), (6, 120), (11, 110), (16, 115), (21, 102), (26, 108), (29, 104)]), spread_pct=0.001)
        return "1D", "BULLISH", pos, nm, "Lower highs & lower lows must not fire HH/HL"

    if sid == 42:  # Lower Highs and Lower Lows
        pos = _bars_from_closes(_interp_waypoints([(0, 125), (6, 120), (11, 110), (16, 115), (21, 102), (26, 108), (29, 104)]), spread_pct=0.001)
        nm = _bars_from_closes(_interp_waypoints([(0, 95), (6, 100), (11, 110), (16, 105), (21, 118), (26, 112), (29, 116)]), spread_pct=0.001)
        return "1D", "BEARISH", pos, nm, "Higher highs & higher lows must not fire LH/LL"

    if sid == 43:  # Failed Breakout (>= 30 bars for 1D TF_MIN_BARS)
        box = _bars_from_closes([100.0 + (4.0 if i % 4 < 2 else -4.0) for i in range(30)], spread_pct=0.002)
        pos = _append_bars(box, [
            (103.5, 105.0, 103.0, 104.2, 120_000, False),
            (104.5, 108.5, 104.0, 106.5, 180_000, False),  # Breaks above ref_hi (~104.2)
            (106.0, 106.5, 101.0, 101.5, 190_000, False),  # Closes back inside!
        ])
        nm = _append_bars(box, [
            (103.5, 105.0, 103.0, 104.2, 120_000, False),
            (104.5, 108.5, 104.0, 107.5, 180_000, False),
            (107.5, 111.0, 107.0, 110.2, 210_000, False),  # Clean hold above resistance!
        ])
        return "1D", "BEARISH", pos, nm, "Successful breakout holding above resistance must not fire Failed Breakout"

    if sid == 44:  # Failed Breakdown (>= 30 bars for 1D TF_MIN_BARS)
        box = _bars_from_closes([100.0 + (4.0 if i % 4 < 2 else -4.0) for i in range(30)], spread_pct=0.002)
        pos = _append_bars(box, [
            (96.5, 97.0, 95.5, 96.0, 120_000, False),
            (95.5, 96.0, 91.5, 93.0, 180_000, False),  # Breaks below ref_lo (~95.8)
            (93.5, 99.0, 93.0, 98.5, 190_000, False),  # Reclaims back inside!
        ])
        nm = _append_bars(box, [
            (96.5, 97.0, 95.5, 96.0, 120_000, False),
            (95.5, 96.0, 91.5, 92.5, 180_000, False),
            (92.0, 92.5, 88.0, 88.5, 210_000, False),  # Continues down, no reclaim!
        ])
        return "1D", "BULLISH", pos, nm, "Breakdown continuing lower without reclaim must not fire Failed Breakdown"

    if sid == 45:  # Swing Failure Pattern (SFP) (>= 30 bars for 1D TF_MIN_BARS)
        base_sfp = _bars_from_closes(_interp_waypoints([(0, 100), (14, 112), (22, 102), (30, 110.5)]), spread_pct=0.001)
        pos = _append_bars(base_sfp, [(110.8, 113.5, 109.5, 110.0, 200_000, False)])  # Sweeps 112.11, closes 110.0!
        nm = _append_bars(base_sfp, [(110.8, 114.5, 110.5, 114.0, 200_000, False)])   # Closes cleanly above 112.11!
        return "1D", "BEARISH", pos, nm, "Breakout closing above swept swing high must not fire SFP"

    if sid == 46:  # Inside Bar (mother range >= 1.2% on 1D)
        pos = _append_bars(flat_base, [
            (100.0, 104.0, 99.5, 103.5, 150_000, False),  # 4.5% mother bar
            (102.0, 103.0, 100.8, 102.2, 90_000, False),  # 2.2% inside bar
        ])
        nm = _append_bars(flat_base, [
            (100.0, 100.3, 100.0, 100.2, 100_000, False),  # Tiny 0.3% mother bar (< 1.2% 1D min!)
            (100.1, 100.25, 100.05, 100.15, 90_000, False),
        ])
        return "1D", "NEUTRAL", pos, nm, "0.3% tiny range Inside Bar below 1.2% 1D minimum must be rejected"

    if sid == 47:  # Outside Bar (bar range >= 1.2% on 1D)
        pos = _append_bars(flat_base, [
            (100.5, 101.2, 100.2, 100.8, 100_000, False),
            (100.0, 103.2, 99.6, 102.8, 180_000, False),  # 3.6% range outside bar!
        ])
        # CRITICAL APOLLOTYRE near-miss: 0.3% tiny Outside Bar!
        nm = _append_bars(flat_base, [
            (450.0, 450.4, 449.8, 450.2, 100_000, False),
            (449.9, 450.8, 449.5, 450.6, 110_000, False),  # ₹1.3 / ₹449.5 = 0.29% range (< 1.2% 1D min!)
        ])
        return "1D", "BULLISH", pos, nm, "0.3% range Outside Bar (APOLLOTYRE ₹1.3 noise bar) must be rejected on 1D"

    if sid == 48:  # Compression / Coil
        wide = [100, 106, 112, 118, 120, 115, 108, 103, 105, 111, 117, 119, 114, 109, 106, 110, 114, 115, 114.8, 115.2, 115.0, 115.1, 114.9, 115.2, 115.0, 115.1, 115.0, 115.1, 115.1, 115.0, 115.1]
        pos = _bars_from_closes(wide, spread_pct=0.001)
        nm = _bars_from_closes(wide[:-5] + [115, 122, 108, 125, 105], spread_pct=0.002)  # Expanding range!
        return "1D", "NEUTRAL", pos, nm, "Expanding 5-bar range must not fire Compression / Coil"

    # ---- HARMONICS (49..58, strict ±3% Fibonacci tolerance) ----
    if sid == 49:  # AB=CD (BC/AB=0.68, CD/AB=1.10; >= 30 bars for 1D TF_MIN_BARS)
        pos = _harmonic_bars([(0, 115), (9, 120.0), (15, 100.0), (21, 113.6), (28, 91.6)])  # AB=20, BC=13.6 (0.68), CD=22 (1.10)
        nm = _harmonic_bars([(0, 115), (9, 120.0), (15, 100.0), (21, 113.6), (28, 78.0)])   # CD/AB=1.78 (outside ±3%!)
        return "1D", "BULLISH", pos, nm, "AB=CD with CD/AB=1.78 outside Fibonacci tolerance must be rejected"

    if sid == 50:  # Gartley (B/XA=0.618, C/AB=0.618, D/XA=0.786)
        # X=100, A=130 (XA=30), B=111.46 (0.618), C=122.92 (0.618 of 18.54), D=106.42 (A-D=23.58 -> 0.786*30)
        pos = _harmonic_bars([(0, 108), (4, 100.0), (10, 130.0), (16, 111.46), (22, 122.92), (28, 106.42)])
        nm = _harmonic_bars([(0, 108), (4, 100.0), (10, 130.0), (16, 111.46), (22, 122.92), (28, 112.0)])  # D/XA=0.60 off!
        return "1D", "BULLISH", pos, nm, "Gartley with D/XA=0.60 (>3% off 0.786) must be rejected"

    if sid == 51:  # Bat (B/XA=0.45, C/AB=0.60, D/XA=0.886)
        # X=100, A=130, B=116.5 (0.45), C=124.6 (0.60 of 13.5), D=103.42 (A-D=26.58 -> 0.886*30)
        pos = _harmonic_bars([(0, 108), (4, 100.0), (10, 130.0), (16, 116.5), (22, 124.6), (28, 103.42)])
        nm = _harmonic_bars([(0, 108), (4, 100.0), (10, 130.0), (16, 116.5), (22, 124.6), (28, 111.0)])
        return "1D", "BULLISH", pos, nm, "Bat with D/XA off by >10% must be rejected"

    if sid == 52:  # Butterfly (B/XA=0.786, C/AB=0.60, D/XA=1.272)
        # X=100, A=130, B=106.42 (0.786), C=120.57 (0.60), D=91.84 (A-D=38.16 -> 1.272*30)
        pos = _harmonic_bars([(0, 108), (4, 100.0), (10, 130.0), (16, 106.42), (22, 120.57), (28, 91.84)])
        nm = _harmonic_bars([(0, 108), (4, 100.0), (10, 130.0), (16, 106.42), (22, 120.57), (28, 102.0)])
        return "1D", "BULLISH", pos, nm, "Butterfly with D/XA=0.93 instead of 1.272 must be rejected"

    if sid == 53:  # Crab (B/XA=0.50, C/AB=0.60, D/XA=1.618)
        # X=100, A=120, B=110 (0.50), C=116 (0.60), D=87.64 (A-D=32.36 -> 1.618*20)
        pos = _harmonic_bars([(0, 106), (4, 100.0), (10, 120.0), (16, 110.0), (22, 116.0), (28, 87.64)])
        nm = _harmonic_bars([(0, 106), (4, 100.0), (10, 120.0), (16, 110.0), (22, 116.0), (28, 98.0)])
        return "1D", "BULLISH", pos, nm, "Crab with D/XA=1.10 instead of 1.618 must be rejected"

    if sid == 54:  # Deep Crab (B/XA=0.886, C/AB=0.60, D/XA=1.618)
        # X=100, A=130, B=103.42 (0.886), C=119.37 (0.60), D=81.46 (A-D=48.54 -> 1.618*30)
        pos = _harmonic_bars([(0, 108), (4, 100.0), (10, 130.0), (16, 103.42), (22, 119.37), (28, 81.46)])
        nm = _harmonic_bars([(0, 108), (4, 100.0), (10, 130.0), (16, 103.42), (22, 119.37), (28, 95.0)])
        return "1D", "BULLISH", pos, nm, "Deep Crab with D/XA=1.17 instead of 1.618 must be rejected"

    if sid == 55:  # Cypher (B/XA=0.50, XC/XA=1.35, D/XC=0.786)
        # X=100, A=120 (XA=20), B=110 (0.50), C=127.0 (XC=27 -> 1.35*20), D=105.78 (C-D=21.22 -> 0.786*27)
        pos = _harmonic_bars([(0, 106), (4, 100.0), (10, 120.0), (16, 110.0), (22, 127.0), (28, 105.78)])
        nm = _harmonic_bars([(0, 106), (4, 100.0), (10, 120.0), (16, 110.0), (22, 127.0), (28, 115.0)])
        return "1D", "BULLISH", pos, nm, "Cypher with D/XC=0.44 instead of 0.786 must be rejected"

    if sid == 56:  # Shark (C/AB=1.35, XD/XA=1.00; make B/XA=0.70 so it doesn't hit 50..55 first!)
        # X=100, A=120, B=106 (AB=14, B/XA=0.70 -> fails 50..55!), C=124.9 (BC=18.9 -> C/AB=1.35), D=80.0 (XD=20 -> XD/XA=1.00)
        pos = _harmonic_bars([(0, 106), (4, 100.0), (10, 120.0), (16, 106.0), (22, 124.9), (28, 80.0)])
        nm = _harmonic_bars([(0, 106), (4, 100.0), (10, 120.0), (16, 106.0), (22, 124.9), (28, 108.0)])
        return "1D", "BULLISH", pos, nm, "Shark with XD/XA=0.40 instead of 0.886..1.13 must be rejected"

    if sid == 57:  # 5-0 Pattern (B/XA=1.35, C/AB=1.80, D/BC=0.50; ensure XD/XA outside Shark)
        # X=110, A=120 (XA=10), B=106.5 (AB=13.5, B/XA=1.35), C=130.8 (BC=24.3, C/AB=1.80), D=118.65 (CD=12.15 -> D/BC=0.50; XD/XA=0.865 outside Shark)
        pos = _harmonic_bars([(0, 115), (4, 110.0), (10, 120.0), (16, 106.5), (22, 130.8), (28, 118.65)])
        nm = _harmonic_bars([(0, 115), (4, 110.0), (10, 120.0), (16, 106.5), (22, 130.8), (28, 110.0)])
        return "1D", "BULLISH", pos, nm, "5-0 Pattern with D/BC=0.86 instead of 0.50 must be rejected"

    if sid == 58:  # Three Drives (6 pivots, ext1=1.40, ext2=1.40)
        # p1=120(H), p2=110(L, d1=10), p3=116(H, r1=6), p4=107.6(L, d2=8.4 -> 1.40*6), p5=114.6(H, r2=7), p6=104.8(L, d3=9.8 -> 1.40*7)
        pos = _harmonic_bars([(0, 114), (4, 120.0), (9, 110.0), (14, 116.0), (19, 107.6), (24, 114.6), (29, 104.8)])
        nm = _harmonic_bars([(0, 114), (4, 120.0), (9, 110.0), (14, 116.0), (19, 107.6), (24, 114.6), (29, 109.0)])
        return "1D", "BULLISH", pos, nm, "Three Drives with ext2=0.80 outside 1.272..1.618 must be rejected"

    # ---- CANDLESTICKS (59..72, strictly CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY) ----
    if sid == 59:  # Doji / Dragonfly Doji
        pos = _append_bars(flat_base, [(100.0, 100.2, 96.0, 100.05, 100_000, False)])  # Dragonfly Doji -> BULLISH
        nm = _append_bars(flat_base, [(100.0, 105.0, 99.8, 104.5, 100_000, False)])    # Large body -> NOT Doji
        return "1D", "BULLISH", pos, nm, "Large-body bar must not fire Doji"

    if sid == 60:  # Hammer (after downtrend)
        pos = _append_bars(down_base, [(100.0, 100.8, 95.0, 100.7, 150_000, False)])  # body=0.7, lw=5.0, uw=0.1 -> Hammer
        nm = _append_bars(down_base, [(100.0, 103.0, 99.8, 102.8, 150_000, False)])   # No lower wick -> NOT Hammer
        return "1D", "BULLISH", pos, nm, "Full-body bar with tiny lower wick must not fire Hammer"

    if sid == 61:  # Marubozu
        pos = _append_bars(flat_base, [(100.0, 103.1, 99.9, 103.0, 200_000, False)])  # body/rng=0.94, body>=1.2%
        nm = _append_bars(flat_base, [(100.0, 100.5, 99.8, 100.4, 100_000, False)])   # Too small (<1.2% body)
        return "1D", "BULLISH", pos, nm, "Tiny 0.4% candle must not fire Marubozu"

    if sid == 62:  # Bullish Engulfing
        pos = _append_bars(flat_base, [
            (104.0, 104.5, 101.5, 102.0, 110_000, False),
            (101.5, 106.0, 101.0, 105.5, 220_000, False),
        ])
        nm = _append_bars(flat_base, [
            (104.0, 104.5, 101.5, 102.0, 110_000, False),
            (102.5, 103.8, 102.2, 103.5, 110_000, False),  # Smaller inside body (Harami, not Engulfing!)
        ])
        return "1D", "BULLISH", pos, nm, "Non-engulfing small body must not fire Engulfing"

    if sid == 63:  # Bullish Harami
        pos = _append_bars(flat_base, [
            (106.0, 106.5, 100.0, 100.5, 160_000, False),
            (102.0, 104.2, 101.8, 103.8, 95_000, False),
        ])
        nm = _append_bars(flat_base, [
            (104.0, 104.5, 101.5, 102.0, 110_000, False),
            (101.0, 106.5, 100.8, 106.0, 200_000, False),  # Engulfing, NOT Harami
        ])
        return "1D", "BULLISH", pos, nm, "Engulfing candle must not fire Harami"

    if sid == 64:  # Piercing Line
        pos = _append_bars(flat_base, [
            (106.0, 106.5, 101.0, 101.5, 150_000, False),
            (100.2, 105.0, 100.0, 104.8, 190_000, False),  # Opens below p1.low, closes above midpoint 103.75 < 106
        ])
        nm = _append_bars(flat_base, [
            (106.0, 106.5, 101.0, 101.5, 150_000, False),
            (100.2, 103.0, 100.0, 102.5, 120_000, False),  # Fails to cross midpoint 103.75
        ])
        return "1D", "BULLISH", pos, nm, "Rebound closing below prior midpoint must not fire Piercing Line"

    if sid == 65:  # Tweezer Bottom (after downtrend)
        pos = _append_bars(down_base, [
            (102.0, 102.5, 99.0, 99.5, 140_000, False),
            (99.6, 102.2, 99.1, 101.8, 160_000, False),  # Lows 99.0 vs 99.1 (0.10% <= 0.25%)
        ])
        nm = _append_bars(down_base, [
            (102.0, 102.5, 99.0, 99.5, 140_000, False),
            (100.5, 103.0, 100.2, 102.5, 140_000, False),  # Lows differ by 1.2% (> 0.25%)
        ])
        return "1D", "BULLISH", pos, nm, "Non-matching lows (>0.25% apart) must not fire Tweezer Bottom"

    if sid == 66:  # Bullish Kicker
        pos = _append_bars(flat_base, [
            (105.0, 105.5, 99.5, 100.0, 110_000, False),
            (108.0, 114.0, 107.8, 113.5, 220_000, False),
        ])
        nm = _append_bars(flat_base, [
            (105.0, 105.5, 99.5, 100.0, 110_000, False),
            (108.0, 114.0, 107.8, 113.5, 220_000, True),  # Corp action gap suppressed!
        ])
        return "1D", "BULLISH", pos, nm, "Bullish Kicker on corporate-action gap must be suppressed"

    if sid == 67:  # Morning Star (mid bar small body 0.10 < body/rng <= 0.30 -> SID 67)
        pos = _append_bars(flat_base, [
            (106.0, 106.5, 100.5, 101.0, 150_000, False),
            (100.2, 101.2, 99.2, 100.6, 90_000, False),  # body/rng = 0.4/2.0 = 0.20 (small, NOT doji)
            (101.0, 105.5, 100.8, 105.0, 200_000, False),
        ])
        nm = _append_bars(flat_base, [
            (106.0, 106.5, 100.5, 101.0, 150_000, False),
            (100.2, 101.2, 99.2, 100.6, 90_000, False),
            (101.0, 102.5, 100.8, 102.0, 120_000, False),  # Closes below midpoint 103.5!
        ])
        return "1D", "BULLISH", pos, nm, "Morning Star failing to close past bar-1 midpoint must be rejected"

    if sid == 68:  # Morning Doji Star (mid bar body/rng <= 0.10 -> SID 68)
        pos = _append_bars(flat_base, [
            (106.0, 106.5, 100.5, 101.0, 150_000, False),
            (100.3, 101.3, 99.3, 100.35, 90_000, False),  # body/rng = 0.05/2.0 = 0.025 (Doji!)
            (101.0, 105.5, 100.8, 105.0, 200_000, False),
        ])
        nm = _append_bars(flat_base, [
            (106.0, 106.5, 100.5, 101.0, 150_000, False),
            (100.2, 101.2, 99.2, 100.8, 90_000, False),  # body/rng=0.30 -> NOT Doji Star
            (101.0, 105.5, 100.8, 105.0, 200_000, False),
        ])
        return "1D", "BULLISH", pos, nm, "Non-doji middle star must not fire Morning Doji Star"

    if sid == 69:  # Three White Soldiers
        pos = _append_bars(flat_base, [
            (100.0, 103.2, 99.8, 103.0, 140_000, False),
            (102.8, 106.2, 102.5, 106.0, 160_000, False),
            (105.8, 109.5, 105.5, 109.2, 190_000, False),
        ])
        nm = _append_bars(flat_base, [
            (100.0, 103.2, 99.8, 103.0, 140_000, False),
            (102.8, 106.2, 102.5, 103.1, 160_000, False),  # Tiny body/long wick (<0.55)
            (105.8, 109.5, 105.5, 109.2, 190_000, False),
        ])
        return "1D", "BULLISH", pos, nm, "Weak-body middle bar must not fire Three White Soldiers"

    if sid == 70:  # Three Inside Up
        pos = _append_bars(flat_base, [
            (106.0, 106.5, 100.5, 101.0, 150_000, False),
            (102.0, 104.2, 101.8, 103.8, 100_000, False),
            (104.0, 108.0, 103.8, 107.5, 200_000, False),
        ])
        nm = _append_bars(flat_base, [
            (106.0, 106.5, 100.5, 101.0, 150_000, False),
            (102.0, 104.2, 101.8, 103.8, 100_000, False),
            (104.0, 105.5, 103.5, 105.0, 120_000, False),  # Fails to close above bar-1 open 106.0!
        ])
        return "1D", "BULLISH", pos, nm, "Bar-3 failing to close above bar-1 open must not fire Three Inside Up"

    if sid == 71:  # Rising/Falling Three Methods canonical group (IDs [31, 71])
        pos = _append_bars(flat_base, [
            (100.0, 108.5, 99.5, 108.0, 200_000, False),
            (107.0, 107.5, 104.5, 105.0, 90_000, False),
            (105.2, 106.0, 103.2, 103.8, 85_000, False),
            (104.0, 104.8, 102.0, 102.5, 80_000, False),
            (103.0, 111.0, 102.8, 110.5, 250_000, False),
        ])
        nm = _append_bars(flat_base, [
            (100.0, 108.5, 99.5, 108.0, 200_000, False),
            (107.0, 107.5, 104.5, 105.0, 90_000, False),
            (105.2, 106.0, 103.2, 103.8, 85_000, False),
            (104.0, 104.8, 102.0, 102.5, 80_000, False),
            (103.0, 106.5, 102.8, 106.0, 120_000, False),  # Fails to close above b0.close 108.0!
        ])
        return "1D", "BULLISH", pos, nm, "Final bar failing to break bar-1 close must not fire Three Methods"

    if sid == 72:  # Upside Tasuki Gap
        pos = _append_bars(flat_base, [
            (100.0, 103.2, 99.8, 103.0, 130_000, False),
            (104.5, 107.2, 104.2, 107.0, 170_000, False),  # Gap up above 103.0
            (106.0, 106.4, 103.4, 103.8, 120_000, False),  # Bear candle dipping into gap without closing it
        ])
        nm = _append_bars(flat_base, [
            (100.0, 103.2, 99.8, 103.0, 130_000, False),
            (104.5, 107.2, 104.2, 107.0, 170_000, True),   # Corp-action gap suppressed!
            (106.0, 106.4, 103.4, 103.8, 120_000, False),
        ])
        return "1D", "BULLISH", pos, nm, "Tasuki Gap on corporate-action gap must be suppressed"

    raise ValueError(f"Unhandled source_pattern_id: {sid}")


def build_all_72_fixtures() -> list[PatternFixtureSpec]:
    """Build complete golden positive + 2 negative fixtures for all 72 source pattern IDs."""
    entries, _ = load_pattern_catalogue_72()
    specs: list[PatternFixtureSpec] = []
    for entry in entries:
        sid = int(entry["source_pattern_id"])
        tf, direction, pos, near_miss, reason = _build_fixture_for_sid(sid)
        # Deterministic calm seeded random walk for this SID (guaranteed not to fire sid)
        rw = make_random_walk_bars(seed=72000 + sid * 13, n_bars=75, sigma=0.004)
        specs.append(PatternFixtureSpec(
            source_pattern_id=sid,
            pattern_name=entry["pattern_name"],
            pattern_family=entry["pattern_family"],
            timeframe=tf,
            expected_direction=direction,
            positive_bars=pos,
            neg_random_walk=rw,
            neg_near_miss=near_miss,
            near_miss_reason=reason,
        ))
    return specs
