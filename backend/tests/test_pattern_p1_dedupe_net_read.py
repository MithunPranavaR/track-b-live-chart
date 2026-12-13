"""P1 Unit Tests: Pivot-overlap de-duplication (>=75% shared pivots) & Net Read conflict resolution."""
from __future__ import annotations

from app.pattern_event_intel.pattern_engine import (
    PatternDetectionResult,
    _cluster_overlapping_detections,
    compute_stock_net_read,
)


def _mk_pat(
    *,
    pid: str,
    name: str,
    family: str,
    tf: str = "1W",
    state: str = "CONFIRMED",
    direction: str = "BEARISH",
    quality: float = 0.72,
    pivots: list[dict] | None = None,
    trigger: float | None = 385.0,
    invalidation: float | None = 435.75,
    start_idx: int = 10,
    end_idx: int = 30,
    detected_idx: int = 32,
) -> PatternDetectionResult:
    return PatternDetectionResult(
        pattern_id=pid,
        source_pattern_ids=[22],
        pattern_name=name,
        pattern_family=family,
        timeframe=tf,
        state=state,
        direction=direction,
        policy_role="RISK_WARNING_LONG_ONLY" if direction == "BEARISH" else "SETUP_CONTEXT_REQUIRES_BREAKOUT_GATES",
        trade_eligibility_impact="RISK_WARNING_OR_INVALIDATE_LONG" if direction == "BEARISH" else "SETUP_CONTEXT_ONLY",
        evidence_grade="B",
        quality_score=quality,
        formation_started_at="2026-07-01",
        formation_ended_at="2026-11-15",
        detected_at="2026-11-20",
        confirmed_at="2026-11-25" if state == "CONFIRMED" else None,
        trigger_level=trigger,
        invalidation_level=invalidation,
        measured_target=None,
        volume_ratio=1.2,
        pivots=pivots or [],
        overlay={},
        tolerances={},
        explanation=name,
        start_idx=start_idx,
        end_idx=end_idx,
        detected_idx=detected_idx,
    )


def test_p1_shared_pivots_collapse_lh_ll_double_top_and_descending_triangle_to_one_primary():
    shared_4 = [
        {"time": "2026-07-10", "price": 438.4, "kind": "HIGH", "label": "H1"},
        {"time": "2026-08-14", "price": 386.3, "kind": "LOW", "label": "L1"},
        {"time": "2026-09-18", "price": 435.8, "kind": "HIGH", "label": "H2"},
        {"time": "2026-10-30", "price": 375.0, "kind": "LOW", "label": "L2"},
    ]
    dt_pivs = shared_4[:3]  # H1, L1, H2 -> 3/3 = 100% shared with shared_4!
    lh_ll = _mk_pat(pid="lower_highs_and_lower_lows", name="Lower Highs and Lower Lows", family="price_structure", state="FAILED", quality=0.76, pivots=shared_4)
    dbl_top = _mk_pat(pid="double_top_m", name="Double Top (M)", family="reversal", state="FAILED", quality=0.74, pivots=dt_pivs)
    desc_tri = _mk_pat(pid="descending_triangle", name="Descending Triangle", family="continuation", state="FAILED", quality=0.75, pivots=shared_4)

    clustered = _cluster_overlapping_detections([lh_ll, dbl_top, desc_tri], "APOLLOTYRE")
    primaries = [d for d in clustered if d.is_primary_in_cluster]
    aliases = [d for d in clustered if not d.is_primary_in_cluster]

    assert len(primaries) == 1
    assert len(aliases) == 2
    # Named geometry (Descending Triangle quality 0.75) beats generic LH/LL (quality 0.76)!
    assert primaries[0].pattern_id == "descending_triangle"
    assert set(primaries[0].aliases) == {"Double Top (M)", "Lower Highs and Lower Lows"}
    assert len({d.overlap_cluster_id for d in clustered}) == 1


def test_p1_compression_and_inside_bar_not_aliased():
    comp = _mk_pat(pid="compression_coil", name="Compression / Coil", family="price_structure", tf="1D", direction="NEUTRAL", state="FORMING", pivots=[], start_idx=20, end_idx=25)
    ib = _mk_pat(pid="inside_bar", name="Inside Bar", family="price_structure", tf="1D", direction="NEUTRAL", state="FORMING", pivots=[], start_idx=24, end_idx=25)
    clustered = _cluster_overlapping_detections([comp, ib], "TEST")
    assert sum(1 for d in clustered if d.is_primary_in_cluster) == 2


def test_p1_net_read_higher_tf_confirmed_outranks_lower_tf_forming():
    w_bull = _mk_pat(pid="double_bottom_w", name="Double Bottom (W)", family="reversal", tf="1W", state="CONFIRMED", direction="BULLISH", quality=0.80, trigger=440.0, invalidation=405.0)
    h1_bear = _mk_pat(pid="bear_flag", name="Bear Flag", family="continuation", tf="1H", state="FORMING", direction="BEARISH", quality=0.65, trigger=445.0, invalidation=458.0)

    nr = compute_stock_net_read(symbol="APOLLOTYRE", detections=[w_bull, h1_bear], latest_close=450.0)
    assert nr["bias"] == "BULLISH"
    assert len(nr["resolved_conflicts"]) == 1
    assert nr["resolved_conflicts"][0]["status"] == "RESOLVED"
    assert "1W > 1H" in nr["resolved_conflicts"][0]["reason"]
    assert nr["key_levels"]
    assert "405.00" in nr["what_flips_it"]


def test_p1_net_read_bullish_1w_vs_bearish_1w_same_state_resolves_to_mixed():
    w_bull = _mk_pat(pid="v_bottom", name="V-Bottom", family="price_structure", tf="1W", state="CONFIRMED", direction="BULLISH", quality=0.72, trigger=430.0, invalidation=375.0)
    w_bear = _mk_pat(pid="descending_triangle", name="Descending Triangle", family="continuation", tf="1W", state="CONFIRMED", direction="BEARISH", quality=0.74, trigger=385.0, invalidation=445.0)

    nr = compute_stock_net_read(symbol="TEST_MIX", detections=[w_bull, w_bear], latest_close=420.0)
    assert nr["bias"] == "MIXED"
    assert len(nr["resolved_conflicts"]) == 1
    assert nr["resolved_conflicts"][0]["status"] == "UNRESOLVED_MIXED"
    assert "445.00" in nr["what_flips_it"] and "375.00" in nr["what_flips_it"]


def test_p1_net_read_ignores_failed_expired_and_aliases():
    failed_bear = _mk_pat(pid="lower_highs_and_lower_lows", name="LH/LL", family="price_structure", tf="1W", state="FAILED", direction="BEARISH")
    expired_bear = _mk_pat(pid="bear_flag", name="Bear Flag", family="continuation", tf="1H", state="EXPIRED", direction="BEARISH")
    active_bull = _mk_pat(pid="double_bottom_w", name="Double Bottom (W)", family="reversal", tf="1D", state="CONFIRMED", direction="BULLISH", trigger=439.8, invalidation=406.1)

    nr = compute_stock_net_read(symbol="APOLLOTYRE", detections=[failed_bear, expired_bear, active_bull], latest_close=456.8)
    assert nr["bias"] == "BULLISH"
    assert nr["bearish_risk_weight"] == 0.0
    assert nr["resolved_conflicts"] == []
    assert nr["active_primary_count"] == 1
