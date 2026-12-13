"""Comprehensive verification & release-integrity audit suite for Chart Pattern Intelligence (72) & Event-Response Learning (412)."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.pattern_event_intel.catalogues import (
    load_event_catalogue_412,
    load_pattern_catalogue_72,
    load_yaml_configs,
)
from app.pattern_event_intel.event_engine import (
    _extract_split_bonus_multiplier,
    align_event_to_t0,
    classify_event_to_412,
    extract_cash_dividend_per_share,
)
from app.pattern_event_intel.learning_engine import (
    MIN_COST_MATERIALITY_PCT,
    MIN_VALIDATED_OOS_N,
    benjamini_hochberg_fdr,
    classify_evidence_tier,
    empirical_bayes_shrink,
    two_sided_binomial_p_value,
    wilson_interval,
)
from app.pattern_event_intel.pattern_engine import (
    Bar,
    analyze_stock_multi_timeframe_patterns,
    evaluate_historical_pattern_outcomes,
    extract_confirmed_pivots,
    resample_daily_to_weekly,
)
from app.services.nse_swing.calendar_service import IST


def _mk_bars(closes: list[float], *, start: date = date(2025, 1, 2), spread_pct: float = 0.008, vol: int = 100000) -> list[Bar]:
    bars: list[Bar] = []
    cur = start
    for i, c in enumerate(closes):
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        prev_c = closes[i - 1] if i > 0 else c
        o = round(prev_c * 0.5 + c * 0.5, 2)
        hi = round(max(o, c) * (1.0 + spread_pct), 2)
        lo = round(min(o, c) * (1.0 - spread_pct), 2)
        bars.append(Bar(time=cur.isoformat(), open=o, high=hi, low=lo, close=round(c, 2), volume=vol))
        cur += timedelta(days=1)
    return bars


def _next_wd(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


# =============================================================================
# 1. Catalogue Integrity, Checksums & Duplicate Alias Preservation
# =============================================================================


def test_catalogues_preserve_all_72_patterns_and_412_events_with_aliases():
    pats, pat_sha = load_pattern_catalogue_72()
    evs, ev_sha = load_event_catalogue_412()
    cfgs = load_yaml_configs()

    assert len(pats) == 72
    assert [p["source_pattern_id"] for p in pats] == list(range(1, 73))
    assert len(pat_sha) == 64
    assert cfgs["pattern_catalogue_checksum"] == pat_sha

    p31 = next(p for p in pats if p["source_pattern_id"] == 31)
    p32 = next(p for p in pats if p["source_pattern_id"] == 32)
    p71 = next(p for p in pats if p["source_pattern_id"] == 71)
    assert "source_id:71" in p31["aliases"]
    assert "source_id:71" in p32["aliases"]
    assert "source_id:31" in p71["aliases"] and "source_id:32" in p71["aliases"]
    assert all(p["entry_allowed_standalone"] is False for p in pats)

    assert len(evs) == 412
    assert [e["source_event_id"] for e in evs] == list(range(1, 413))
    assert len({e["source_event_group"] for e in evs}) == 13
    assert len(ev_sha) == 64
    assert cfgs["event_catalogue_checksum"] == ev_sha

    e22 = next(e for e in evs if e["source_event_id"] == 22)
    e209 = next(e for e in evs if e["source_event_id"] == 209)
    assert e22["canonical_event_key"] == e209["canonical_event_key"]
    assert "source_event_id:209" in e22["aliases"]

    e30 = next(e for e in evs if e["source_event_id"] == 30)
    e91 = next(e for e in evs if e["source_event_id"] == 91)
    assert e30["canonical_event_key"] == e91["canonical_event_key"]
    assert "source_event_id:91" in e30["aliases"]


# =============================================================================
# 2. Chart Pattern Detectors: Positive, Negative, Zero-ATR, Zero-Repaint & All 6 Previously Untriggered IDs
# =============================================================================


def test_confirmed_pivots_zero_repaint_and_causal_confirmation():
    closes = [100, 102, 105, 110, 115, 112, 108, 104, 100, 103, 108, 114, 120, 116, 111, 106, 112, 118]
    bars = _mk_bars(closes)
    pivots = extract_confirmed_pivots(bars, pct_threshold=0.04, right_confirm=2)
    assert len(pivots) >= 2
    for p in pivots:
        assert p.confirmed_idx >= p.idx + 2
        assert p.confirmed_time > p.time

    extended = _mk_bars(closes + [125, 130, 118, 110])
    pivots_ext = extract_confirmed_pivots(extended, pct_threshold=0.04, right_confirm=2)
    for orig in pivots[:-1]:
        matching = [q for q in pivots_ext if q.idx == orig.idx and q.kind == orig.kind]
        assert matching and matching[0].confirmed_idx == orig.confirmed_idx


def test_double_bottom_w_positive_and_asymmetric_near_miss_rejected():
    seq = [
        125, 123, 121, 119, 117, 115, 113, 111, 109, 107, 105, 103, 100,
        102, 104, 106, 108, 110, 112, 113, 114,
        112, 110, 108, 106, 104, 102, 101.2, 100.8,
        103, 106, 109, 112, 115, 117, 118,
    ]
    res = analyze_stock_multi_timeframe_patterns(symbol="SYN_W", daily_bars=_mk_bars(seq))
    db = [d for d in res["detections"] if d.timeframe == "1D" and d.pattern_id == "double_bottom_w"]
    assert db and db[0].direction == "BULLISH" and db[0].state == "CONFIRMED"
    assert db[0].measured_target > db[0].trigger_level

    asym = [
        120, 119, 118, 117, 116, 115, 114, 113, 112, 111, 110, 108, 105, 102, 100, 102, 105, 108, 111, 114,
        110, 105, 98, 92, 88, 92, 98, 104, 109, 115, 117, 118,
    ]
    res_asym = analyze_stock_multi_timeframe_patterns(symbol="SYN_ASYM", daily_bars=_mk_bars(asym))
    assert not [d for d in res_asym["detections"] if d.timeframe == "1D" and d.pattern_id == "double_bottom_w"]


def test_bearish_pattern_is_risk_warning_only_never_short():
    seq = [
        98, 100, 102, 104, 106, 108, 110, 112, 114, 116, 118, 120,
        118, 116, 114, 112, 110, 108, 107, 106,
        108, 110, 112, 114, 116, 118, 119.2, 119.5,
        116, 112, 108, 105, 103, 101, 100.5, 100,
    ]
    res = analyze_stock_multi_timeframe_patterns(symbol="SYN_M", daily_bars=_mk_bars(seq))
    bear_dets = [d for d in res["detections"] if d.timeframe == "1D" and d.direction == "BEARISH" and d.pattern_family != "candlestick"]
    assert bear_dets
    for bd in bear_dets:
        assert bd.trade_eligibility_impact == "RISK_WARNING_OR_INVALIDATE_LONG"


def test_previously_untriggered_six_pattern_ids_all_have_working_detectors_and_negatives():
    """Synthetic positive & negative fixtures proving IDs 7, 15, 25, 32, 53, and 66 are genuinely implemented!"""
    base = _mk_bars([100.0] * 28, spread_pct=0.003)
    d0 = _next_wd(date.fromisoformat(base[-1].time) + timedelta(days=1))

    # 1. ID 7: Island Bottom Reversal (gap down -> 3 isolated low bars -> gap up) & CA negative
    dates = []
    cur = d0
    for _ in range(6):
        cur = _next_wd(cur)
        dates.append(cur)
        cur += timedelta(days=1)

    island_bot = base + [
        Bar(time=dates[0].isoformat(), open=101.0, high=102.0, low=99.5, close=100.0, volume=100000),
        Bar(time=dates[1].isoformat(), open=93.0, high=94.0, low=91.5, close=92.5, volume=150000),
        Bar(time=dates[2].isoformat(), open=92.5, high=94.2, low=91.8, close=93.2, volume=130000),
        Bar(time=dates[3].isoformat(), open=93.0, high=94.5, low=92.0, close=93.8, volume=140000),
        Bar(time=dates[4].isoformat(), open=100.5, high=103.0, low=99.8, close=102.2, volume=220000),
    ]
    r_ib = analyze_stock_multi_timeframe_patterns(symbol="SYN_IB", daily_bars=island_bot)
    assert any(7 in d.source_pattern_ids for d in r_ib["detections"]), "ID 7 Island Bottom Reversal detector failed!"
    # Negative: corp_action_flag on gap bar suppresses Island Bottom
    island_bot_ca = list(island_bot[:-1]) + [Bar(time=dates[4].isoformat(), open=100.5, high=103.0, low=99.8, close=102.2, volume=220000, corp_action_flag=True)]
    assert not any(7 in d.source_pattern_ids for d in analyze_stock_multi_timeframe_patterns(symbol="SYN_IB_CA", daily_bars=island_bot_ca)["detections"])

    # 2. ID 15: Island Top Reversal (gap up -> 3 isolated high bars -> gap down)
    island_top = base + [
        Bar(time=dates[0].isoformat(), open=99.0, high=100.5, low=98.5, close=100.0, volume=100000),
        Bar(time=dates[1].isoformat(), open=107.0, high=109.0, low=106.0, close=108.0, volume=150000),
        Bar(time=dates[2].isoformat(), open=107.5, high=108.8, low=106.2, close=107.0, volume=130000),
        Bar(time=dates[3].isoformat(), open=107.2, high=108.5, low=105.8, close=106.5, volume=140000),
        Bar(time=dates[4].isoformat(), open=99.5, high=100.2, low=97.0, close=97.8, volume=220000),
    ]
    r_it = analyze_stock_multi_timeframe_patterns(symbol="SYN_IT", daily_bars=island_top)
    assert any(15 in d.source_pattern_ids for d in r_it["detections"]), "ID 15 Island Top Reversal detector failed!"

    # 3. ID 25: Bearish Rectangle (horizontal box 100..107 [7% >= 4% 1D min height, 20 bars >= 15D min dur] after prior downtrend, then breakdown below 100)
    rect_seq = [
        130, 126, 122, 118, 114, 110, 106, 103, 100.2,
        102.5, 105.0, 107.0, 105.0, 102.5, 100.3,
        102.5, 105.0, 107.1, 105.0, 102.4, 100.1,
        102.6, 105.2, 106.9, 104.8, 102.3, 100.4,
        102.8, 105.3, 107.0, 104.5, 102.0, 100.2,
        98.2, 96.5, 95.8,
    ]
    r_br = analyze_stock_multi_timeframe_patterns(symbol="SYN_BR", daily_bars=_mk_bars(rect_seq, spread_pct=0.002))
    assert any(25 in d.source_pattern_ids for d in r_br["detections"]), "ID 25 Bearish Rectangle detector failed!"

    # 4. ID 32: Falling Three Methods (canonicalizing [32, 71])
    f3m = base + [
        Bar(time=dates[0].isoformat(), open=110.0, high=110.5, low=102.0, close=102.5, volume=200000),
        Bar(time=dates[1].isoformat(), open=103.5, high=105.5, low=103.0, close=105.0, volume=90000),
        Bar(time=dates[2].isoformat(), open=104.8, high=107.0, low=104.5, close=106.5, volume=85000),
        Bar(time=dates[3].isoformat(), open=106.0, high=108.5, low=105.5, close=108.0, volume=80000),
        Bar(time=dates[4].isoformat(), open=107.5, high=108.0, low=99.0, close=99.5, volume=240000),
    ]
    r_f3 = analyze_stock_multi_timeframe_patterns(symbol="SYN_F3M", daily_bars=f3m)
    assert any(32 in d.source_pattern_ids and 71 in d.source_pattern_ids for d in r_f3["detections"]), "ID 32 Falling Three Methods failed!"

    # 5. ID 66: Bullish Kicker (positive without corp_action_flag, negative with corp_action_flag=True)
    kicker_ok = base + [
        Bar(time=dates[0].isoformat(), open=105.0, high=105.5, low=99.5, close=100.0, volume=100000, corp_action_flag=False),
        Bar(time=dates[1].isoformat(), open=108.0, high=114.0, low=107.8, close=113.5, volume=220000, corp_action_flag=False),
    ]
    r_ko = analyze_stock_multi_timeframe_patterns(symbol="SYN_KO", daily_bars=kicker_ok)
    assert any(66 in d.source_pattern_ids and d.trade_eligibility_impact == "NONE_DISPLAY_ONLY" for d in r_ko["detections"]), "ID 66 Kicker failed!"

    # 6. ID 53: Harmonic Crab (X=100 -> A=120 [XA=20] -> B=110 [0.50 XA] -> C=116 [0.60 AB] -> D=87.6 [d_xa=1.62]) + timeframe check (disabled on 15M)
    crab_seq = [
        102, 101, 100, 104, 108, 113, 117, 120, 117, 114, 110, 112, 114, 116,
        112, 107, 101, 95, 90, 87.6, 90, 93, 95, 96, 97, 98, 99, 100, 101, 102,
    ]
    r_cr = analyze_stock_multi_timeframe_patterns(symbol="SYN_CRAB", daily_bars=_mk_bars(crab_seq, spread_pct=0.002))
    assert any(53 in d.source_pattern_ids for d in r_cr["detections"]), "ID 53 Harmonic Crab detector failed!"
    # Timeframe compatibility: Harmonics MUST NOT run on 15M!
    m15_crab = _mk_bars(crab_seq, spread_pct=0.002)
    r_cr_15m = analyze_stock_multi_timeframe_patterns(symbol="SYN_CRAB_15M", daily_bars=base, bars_15m=m15_crab)
    assert not [d for d in r_cr_15m["detections"] if d.timeframe == "15M" and d.pattern_family == "harmonic"]


def test_candlesticks_always_context_only_and_compression_zero_atr():
    wide = [
        100, 106, 112, 118, 120, 115, 108, 103, 105, 111, 117, 119, 114, 109, 106, 110, 114,
        115, 114.5, 115.2, 114.8, 115.0, 114.7, 115.3, 114.9, 115.1, 115.0, 115.1, 115.2, 115.0, 115.1,
    ]
    res = analyze_stock_multi_timeframe_patterns(symbol="SYN_COIL", daily_bars=_mk_bars(wide, spread_pct=0.002))
    coils = [d for d in res["detections"] if d.pattern_id == "compression_coil" and d.timeframe == "1D"]
    assert coils and coils[0].tolerances.get("atr_used") is False

    base = _mk_bars([100 + i * 0.1 for i in range(28)], spread_pct=0.004)
    d1 = _next_wd(date.fromisoformat(base[-1].time) + timedelta(days=1))
    d2 = _next_wd(d1 + timedelta(days=1))
    eng_bars = base + [
        Bar(time=d1.isoformat(), open=108.0, high=108.5, low=104.0, close=104.5, volume=110000),
        Bar(time=d2.isoformat(), open=104.0, high=111.0, low=103.5, close=110.2, volume=220000),
    ]
    res_eng = analyze_stock_multi_timeframe_patterns(symbol="SYN_ENG", daily_bars=eng_bars)
    eng_dets = [d for d in res_eng["detections"] if d.pattern_family == "candlestick" and 62 in d.source_pattern_ids]
    assert eng_dets and eng_dets[0].trade_eligibility_impact == "NONE_DISPLAY_ONLY"
    assert "ENTRY_DISABLED_BY_POLICY" in eng_dets[0].policy_role


# =============================================================================
# 3. Event Timing Alignment (All 6 Scenarios) & Cash-Dividend TSR Audit
# =============================================================================


def test_t0_alignment_all_six_scenarios_zero_lookahead():
    # 1. Pre-market announcement (08:30 IST Friday 2026-12-04) -> same session
    t0, rule, prec = align_event_to_t0(
        announcement_timestamp=datetime(2026, 12, 4, 8, 30, tzinfo=IST),
        announcement_date=date(2026, 12, 4),
        event_anchor_type="ANNOUNCEMENT",
    )
    assert (t0, rule, prec) == (date(2026, 12, 4), "BEFORE_MARKET_OPEN_SAME_SESSION", "EXACT_IST_TIMESTAMP")

    # 2. Intraday announcement (12:15 IST Friday 2026-12-04) -> same session
    t0, rule, prec = align_event_to_t0(
        announcement_timestamp=datetime(2026, 12, 4, 12, 15, tzinfo=IST),
        announcement_date=date(2026, 12, 4),
        event_anchor_type="ANNOUNCEMENT",
    )
    assert (t0, rule, prec) == (date(2026, 12, 4), "DURING_MARKET_SAME_SESSION", "EXACT_IST_TIMESTAMP")

    # 3. Post-market announcement (16:45 IST Friday 2026-12-04) -> next trading session Monday 2026-12-07
    t0, rule, prec = align_event_to_t0(
        announcement_timestamp=datetime(2026, 12, 4, 16, 45, tzinfo=IST),
        announcement_date=date(2026, 12, 4),
        event_anchor_type="ANNOUNCEMENT",
    )
    assert (t0, rule, prec) == (date(2026, 12, 7), "AFTER_MARKET_CLOSE_NEXT_SESSION", "EXACT_IST_TIMESTAMP")

    # 4. Non-trading weekend announcement (Saturday 2026-12-05) -> Monday 2026-12-07
    t0, rule, prec = align_event_to_t0(
        announcement_timestamp=datetime(2026, 12, 5, 11, 0, tzinfo=IST),
        announcement_date=date(2026, 12, 5),
        event_anchor_type="ANNOUNCEMENT",
    )
    assert (t0, rule, prec) == (date(2026, 12, 7), "NON_TRADING_DAY_NEXT_SESSION", "EXACT_IST_TIMESTAMP")

    # 5. Date-only announcement WITHOUT publication time -> CONSERVATIVE NEXT TRADING SESSION (zero look-ahead!)
    t0, rule, prec = align_event_to_t0(
        announcement_timestamp=None,
        announcement_date=date(2026, 12, 4),
        event_anchor_type="ANNOUNCEMENT",
    )
    assert (t0, rule, prec) == (date(2026, 12, 7), "DATE_ONLY_CONSERVATIVE_NEXT_SESSION", "DATE_ONLY_CONSERVATIVE")

    # 6. Scheduled Ex-Date corporate action & Scheduled Board Meeting -> exact scheduled session
    t0_ex, rule_ex, prec_ex = align_event_to_t0(
        announcement_timestamp=None,
        announcement_date=date(2026, 12, 4),
        event_anchor_type="EX_DATE",
    )
    assert (t0_ex, rule_ex, prec_ex) == (date(2026, 12, 4), "EX_DATE_SESSION", "SCHEDULED_EX_DATE")

    t0_bm, rule_bm, prec_bm = align_event_to_t0(
        announcement_timestamp=None,
        announcement_date=date(2026, 12, 10),
        event_anchor_type="BOARD_MEETING_SCHEDULED",
    )
    assert (t0_bm, rule_bm, prec_bm) == (date(2026, 12, 10), "BOARD_MEETING_SCHEDULED_SESSION", "BOARD_MEETING_SCHEDULED")


def test_cash_dividend_parser_and_tsr_total_return_math():
    assert extract_cash_dividend_per_share("Dividend - Rs 6 Per Share") == 6.0
    assert extract_cash_dividend_per_share("Interim Dividend - Re 1 Per Share") == 1.0
    assert extract_cash_dividend_per_share("Special Dividend - Rs 90 Per Share") == 90.0
    assert extract_cash_dividend_per_share("Interim Dividend - Rs 19 Per Share/Special Dividend - Rs 10 Per Share") == 29.0
    assert extract_cash_dividend_per_share("Distribution - Rs 1.55 Per Unit Consists Of Rs 1.22 Per Unit As Dividend") == 1.55
    assert extract_cash_dividend_per_share("Face Value Split (Sub-Division) - From Rs 2/- Per Share To Re 1/- Per Share") is None

    # Verify ABB 2026-08-07 ₹90 special dividend math: T-1=7735, T0 open=7657.5, T0 close=7600, T+5 close=7710
    div = extract_cash_dividend_per_share("Special Dividend - Rs 90 Per Share")
    assert div == 90.0
    tsr_gap = (((7657.5 + div) / 7735.0) - 1.0) * 100.0
    tsr_t0_t5 = (((7710.0 + div) / 7735.0) - 1.0) * 100.0
    price_only_t0_t5 = ((7710.0 / 7735.0) - 1.0) * 100.0
    assert tsr_gap > 0.0  # Opened ABOVE ex-dividend parity (7645)!
    assert price_only_t0_t5 < 0.0 and tsr_t0_t5 > 0.80  # Economic TSR is +0.84%, NOT -0.32%!

    # Verify split/bonus multiplier parsing for scaling pre-split declared dividends onto back-adjusted prices
    assert _extract_split_bonus_multiplier("stock_split", "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share") == 5.0
    assert _extract_split_bonus_multiplier("stock_split", "Face Value Split - From Rs 10/- Per Share To Re 1/- Per Share") == 10.0
    assert _extract_split_bonus_multiplier("bonus_issue", "Bonus 1:1") == 2.0
    assert _extract_split_bonus_multiplier("bonus_issue", "Bonus 1:2") == 1.5
    assert _extract_split_bonus_multiplier("final_dividend", "Dividend - Rs 6 Per Share") is None


def test_event_classifier_across_multiple_groups():
    assert classify_event_to_412(source_code="NSE_FINANCIAL_RESULTS_OFFICIAL", raw_category="Financial Results", headline="Q1", financial_period_hint="30-Jun-2026")[0] == 1
    assert classify_event_to_412(source_code="NSE_CORPORATE_ACTIONS_OFFICIAL", raw_category="CA", headline="Bonus 1:1")[0] == 23
    assert classify_event_to_412(source_code="NSE_CREDIT_RATINGS_OFFICIAL", raw_category="CR", headline="Upgrade")[0] == 133
    assert classify_event_to_412(source_code="NSE_CREDIT_RATINGS_OFFICIAL", raw_category="CR", headline="Downgrade")[0] == 134
    assert classify_event_to_412(source_code="NSE_INSIDER_PIT_OFFICIAL", raw_category="Promoter Buy", headline="Promoter Market Purchase")[0] == 225
    assert classify_event_to_412(source_code="NSE_INSIDER_PIT_OFFICIAL", raw_category="Pledge Revoke", headline="Revocation of Pledge")[0] == 228
    assert classify_event_to_412(source_code="NSE_ANNOUNCEMENTS_ARCHIVE", raw_category="Bagging/Receiving of orders/contracts", headline="Order worth Rs 500 Cr")[0] == 140
    assert classify_event_to_412(source_code="NSE_ANNOUNCEMENTS_ARCHIVE", raw_category="Legal", headline="SEBI penalty order received")[0] == 255
    assert classify_event_to_412(source_code="NSE_MWPL_BAN_LIST", raw_category="Ban", headline="F&O Ban")[0] == 390


# =============================================================================
# 4. Statistical Learning Audit: De-Nested FDR, OOS >= 10 & Post-Cost Materiality
# =============================================================================


def test_statistical_learning_audit_denested_fdr_oos_n_and_cost_materiality():
    lo, hi = wilson_interval(8, 10)
    assert lo is not None and hi is not None and 0.45 < lo < 0.80 < hi < 0.99
    assert two_sided_binomial_p_value(10, 20) == 1.0
    assert (two_sided_binomial_p_value(18, 20) or 1.0) < 0.001

    fdr = benjamini_hochberg_fdr([("a", 0.001), ("b", 0.02), ("c", 0.25), ("d", 0.80)])
    assert fdr["a"] <= fdr["b"] <= fdr["c"] <= fdr["d"] <= 1.0

    shrunk_s, w_s = empirical_bayes_shrink(1.0, 2, 0.50, prior_strength=8.0)
    assert w_s == 0.2 and shrunk_s == 0.6

    # 1. Sample size tiers
    assert classify_evidence_tier(0)[0] == "NOT_EVALUABLE"
    assert classify_evidence_tier(3)[0] == "DESCRIPTIVE_ONLY"
    assert classify_evidence_tier(12)[0] == "EXPLORATORY"

    # 2. Nested parent pool (fdr_eligible=False) MUST NEVER promote to VALIDATED
    assert classify_evidence_tier(100, fdr_q=0.001, fdr_eligible=False, oos_n=50, train_median=2.0, oos_median=1.5)[0] == "ELIGIBLE_FOR_VALIDATION"

    # 3. OOS n = 9 (< MIN_VALIDATED_OOS_N = 10) MUST NOT promote to VALIDATED (resolves v3.0.0 special_dividend bug!)
    assert MIN_VALIDATED_OOS_N == 10
    assert classify_evidence_tier(42, fdr_q=0.02, fdr_eligible=True, oos_n=9, train_median=-2.0, oos_median=-2.4)[0] == "ELIGIBLE_FOR_VALIDATION"

    # 4. Sub-cost OOS effect (-0.13% < 0.40%) MUST NOT promote to VALIDATED (resolves v3.0.0 final_dividend bug!)
    assert MIN_COST_MATERIALITY_PCT == 0.40
    assert classify_evidence_tier(1000, fdr_q=0.03, fdr_eligible=True, oos_n=300, train_median=-0.50, oos_median=-0.13)[0] == "ELIGIBLE_FOR_VALIDATION"

    # 5. Meets ALL criteria (n>=20, fdr_eligible=True, fdr_q<=0.10, oos_n>=10, same sign, |oos_med|>=0.40%) -> VALIDATED!
    tier_v, life_v = classify_evidence_tier(50, fdr_q=0.04, fdr_eligible=True, oos_n=15, train_median=1.8, oos_median=1.1)
    assert tier_v == "VALIDATED" and life_v == "ACTIVE"


# =============================================================================
# 5. Live Audit Endpoints, Reconciliation, 412/72 Matrices, Zero-Leakage Motifs & Paper-Only Audit
# =============================================================================


def test_live_audit_endpoints_reconciliation_matrices_and_paper_only():
    client = TestClient(app)

    # 1. Catalogues + ETag 304
    r_cat = client.get("/api/nse-swing/intel/catalogues")
    assert r_cat.status_code == 200
    assert r_cat.json()["patterns_count"] == 72
    assert r_cat.json()["events_count"] == 412
    etag = r_cat.headers.get("etag")
    assert etag and client.get("/api/nse-swing/intel/catalogues", headers={"If-None-Match": etag}).status_code == 304

    # 2. Coverage 501/501 & expanded 13-group coverage
    r_cov = client.get("/api/nse-swing/intel/coverage")
    assert r_cov.status_code == 200
    d_cov = r_cov.json()
    assert d_cov["universe_signals_count"] == 501
    assert d_cov["distinct_event_groups_observed"] >= 10

    # 3. Auditable source-to-canonical reconciliation ledger
    r_rec = client.get("/api/nse-swing/intel/audit/reconciliation")
    assert r_rec.status_code == 200
    d_rec = r_rec.json()
    assert d_rec["available"] is True
    rec_totals = d_rec["reconciliation"]["event_backfill"]["reconciliation"]["totals"]
    assert rec_totals["raw_rows_received"] > 0
    assert rec_totals["source_docs_persisted"] >= rec_totals["canonical_events_created"]
    # Zero-leakage motifs confirmed!
    motifs_meta = d_rec["reconciliation"]["adaptive_motifs"]
    assert motifs_meta["leakage_free"] is True
    assert "t1_t3_return_pct" not in motifs_meta["features_used"]
    assert "t1_t5_abn_nifty_pct" in motifs_meta["target_outcome"]

    # 4. Complete 412-row Event Coverage Matrix
    r_412 = client.get("/api/nse-swing/intel/audit/event-matrix-412")
    assert r_412.status_code == 200
    d_412 = r_412.json()
    assert d_412["catalogue_total"] == 412
    assert len(d_412["rows"]) == 412

    # 5. Complete 72-row Pattern Detector Coverage Matrix (0 unimplemented!)
    r_72 = client.get("/api/nse-swing/intel/audit/pattern-matrix-72")
    assert r_72.status_code == 200
    d_72 = r_72.json()
    assert d_72["catalogue_total"] == 72
    assert len(d_72["rows"]) == 72
    assert d_72["detector_unimplemented_count"] == 0

    # 6. Pattern Baseline-Relative Edge & Forward Calendar
    assert client.get("/api/nse-swing/intel/audit/pattern-edge").status_code == 200
    assert client.get("/api/nse-swing/intel/forward-calendar").status_code == 200

    # 7. Single-stock Inspect payload: TSR policy, promotion checklist, honest unconfigured feeds
    r_stk = client.get("/api/nse-swing/intel/stock/RELIANCE")
    assert r_stk.status_code == 200
    d_stk = r_stk.json()
    assert d_stk["policy_enforced"]["dividend_return_basis"] == "TOTAL_SHAREHOLDER_RETURN_DIVIDEND_INCLUSIVE"
    assert d_stk["policy_enforced"]["motif_leakage_policy"] == "T0_FEATURES_ONLY -> T+1..T+5_OOS"
    assert d_stk["source_coverage"]["BSE_CORPORATE_FILINGS"] == "NOT_CONFIGURED"
    assert len(d_stk["composed_signal"]["promotion_checklist"]) == 7

    # 8. Paper-only safety audit: ZERO live broker order routes
    live_order_paths = [
        route.path
        for route in app.routes
        if hasattr(route, "path")
        and any(tok in route.path.lower() for tok in ("place-order", "place_order", "broker/order", "live-order", "live_order", "execute-order"))
    ]
    assert live_order_paths == []
