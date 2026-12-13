"""Package P3 Tests: All 72 Golden Synthetic Fixtures (Positive + 2 Negatives each) & Detector Geometry Sanity."""
from __future__ import annotations

import pytest

from app.pattern_event_intel.pattern_config import ATR_ENABLED
from app.pattern_event_intel.pattern_engine import analyze_stock_multi_timeframe_patterns
from tests.fixtures.patterns import PatternFixtureSpec, build_all_72_fixtures

ALL_72_SPECS: list[PatternFixtureSpec] = build_all_72_fixtures()


def _detect_for_tf(bars, tf: str):
    if tf == "1D":
        return analyze_stock_multi_timeframe_patterns(symbol="GOLDEN_1D", daily_bars=bars)["detections"]
    if tf == "1W":
        return analyze_stock_multi_timeframe_patterns(symbol="GOLDEN_1W", daily_bars=[], weekly_bars=bars)["detections"]
    if tf == "1H":
        return analyze_stock_multi_timeframe_patterns(symbol="GOLDEN_1H", daily_bars=[], bars_1h=bars)["detections"]
    return analyze_stock_multi_timeframe_patterns(symbol="GOLDEN_15M", daily_bars=[], bars_15m=bars)["detections"]


def test_p3_catalogue_covers_all_72_source_ids_and_zero_atr():
    assert ATR_ENABLED is False
    sids = [s.source_pattern_id for s in ALL_72_SPECS]
    assert sids == list(range(1, 73)), "Golden fixture suite must cover exact source_pattern_ids 1..72"


@pytest.mark.parametrize("spec", ALL_72_SPECS, ids=lambda s: f"SID_{s.source_pattern_id:02d}_{s.pattern_name[:28]}")
def test_p3_golden_positive_and_two_negatives(spec: PatternFixtureSpec):
    # 1. POSITIVE FIXTURE: must detect exact source_pattern_id on expected TF and direction
    pos_dets = _detect_for_tf(spec.positive_bars, spec.timeframe)
    matches = [d for d in pos_dets if spec.source_pattern_id in d.source_pattern_ids and d.timeframe == spec.timeframe]
    assert matches, (
        f"SID #{spec.source_pattern_id} ({spec.pattern_name}) FAILED positive fixture! "
        f"Got: {[(d.source_pattern_ids, d.pattern_name, d.direction, d.state) for d in pos_dets]}"
    )
    m = matches[0]
    assert m.direction == spec.expected_direction, (
        f"SID #{spec.source_pattern_id} ({spec.pattern_name}) direction mismatch: "
        f"expected {spec.expected_direction}, got {m.direction}"
    )
    assert m.pattern_name and isinstance(m.pattern_name, str)
    # Hard policy invariants verified on every positive fixture
    if spec.pattern_family == "candlestick":
        if spec.source_pattern_id == 71:
            # SID 71 canonicalizes into SID 31/32 (continuation/candlestick) — always context-only, never standalone entry
            assert m.trade_eligibility_impact in {"NONE_DISPLAY_ONLY", "CONTEXT_ONLY"}
            assert m.policy_role.startswith("CONTEXT_ONLY")
        else:
            assert m.trade_eligibility_impact == "NONE_DISPLAY_ONLY"
            assert "ENTRY_DISABLED_BY_POLICY" in m.policy_role
    if m.direction == "BEARISH" and spec.pattern_family != "candlestick":
        assert m.policy_role == "RISK_WARNING_LONG_ONLY"
    # Overlay boundary non-crossing check whenever upper_line & lower_line are present
    ovl = m.overlay or {}
    if "upper_line" in ovl and "lower_line" in ovl:
        u0, u1 = ovl["upper_line"][0]["price"], ovl["upper_line"][-1]["price"]
        l0, l1 = ovl["lower_line"][0]["price"], ovl["lower_line"][-1]["price"]
        assert u0 > l0 and u1 > l1, f"SID #{spec.source_pattern_id} produced crossing boundary lines: U=({u0},{u1}), L=({l0},{l1})"

    # 2. NEGATIVE #1 (SEEDED RANDOM WALK): must NOT fire this pattern
    rw_dets = _detect_for_tf(spec.neg_random_walk, spec.timeframe)
    rw_hits = [d for d in rw_dets if spec.source_pattern_id in d.source_pattern_ids and d.timeframe == spec.timeframe]
    assert not rw_hits, f"SID #{spec.source_pattern_id} ({spec.pattern_name}) falsely fired on seeded random walk!"

    # 3. NEGATIVE #2 (ADVERSARIAL NEAR-MISS): must NOT fire this pattern
    nm_dets = _detect_for_tf(spec.neg_near_miss, spec.timeframe)
    nm_hits = [d for d in nm_dets if spec.source_pattern_id in d.source_pattern_ids and d.timeframe == spec.timeframe]
    assert not nm_hits, (
        f"SID #{spec.source_pattern_id} ({spec.pattern_name}) FAILED near-miss negative ({spec.near_miss_reason})! "
        f"Unexpectedly fired: {[(d.source_pattern_ids, d.pattern_name, d.state) for d in nm_hits]}"
    )


def test_p3_harmonics_strictly_disabled_on_15m():
    """Verify none of the 10 harmonic golden fixtures (#49..#58) fire on 15M."""
    for spec in ALL_72_SPECS:
        if 49 <= spec.source_pattern_id <= 58:
            dets_15m = analyze_stock_multi_timeframe_patterns(
                symbol="HARM_15M",
                daily_bars=[],
                bars_15m=spec.positive_bars,
            )["detections"]
            assert not [d for d in dets_15m if d.timeframe == "15M" and d.pattern_family == "harmonic"], (
                f"Harmonic SID #{spec.source_pattern_id} should never execute on 15M"
            )
