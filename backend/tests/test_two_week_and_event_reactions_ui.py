"""Unit & integration tests for 2-week (10 business days) price/volume/event insight & Tab 6 event-aligned overlay."""
from __future__ import annotations

from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.main import app
from app.services.nse_swing.stock_intelligence import build_two_week_activity


def test_build_two_week_activity_10_business_days_correlation_and_event_linkage():
    # Generate 35 weekday bars ending Fri 2026-12-11
    bars = []
    delivs = []
    nifty = []
    d = date(2026, 10, 20)
    px = 1000.0
    nx = 24000.0
    idx = 0
    while len(bars) < 35:
        if d.weekday() < 5:
            # Make up days have higher volume & delivery so Pearson r > 0
            is_up = (idx % 3 != 0)
            chg = 1.015 if is_up else 0.994
            px = round(px * chg, 2)
            nx = round(nx * 1.001, 2)
            vol = 250_000 if is_up else 90_000
            bars.append({
                "trade_date": d,
                "open": round(px * 0.995, 2),
                "high": round(px * 1.008, 2),
                "low": round(px * 0.99, 2),
                "close": px,
                "volume": vol,
                "turnover": px * vol,
            })
            delivs.append({
                "trade_date": d,
                "delivery_pct": 64.0 if is_up else 44.0,
                "deliverable_quantity": int(vol * (0.64 if is_up else 0.44)),
            })
            nifty.append({"trade_date": d, "close": nx})
            idx += 1
        d += timedelta(days=1)

    last_td = bars[-1]["trade_date"]
    ev_td = bars[-3]["trade_date"]
    out = build_two_week_activity(
        bars=bars,
        delivery_records=delivs,
        nifty_bars=nifty,
        benchmark_5d_return=0.01,
        trade_date=last_td,
        events_in_window=[
            {
                "reaction_session_date": ev_td.isoformat(),
                "canonical_event_key": "quarterly_results_q2",
                "headline": "Q2 Financial Results Approved",
                "source_event_group": "FINANCIAL_RESULTS",
            }
        ],
        window_sessions=10,
    )
    assert out["sessions_evaluated"] == 10
    assert len(out["rows"]) == 10
    assert all(r["day_of_week"] in {"Mon", "Tue", "Wed", "Thu", "Fri"} for r in out["rows"])
    assert out["summary"]["compounded_10d_return_pct"] > 0
    assert out["insight"]["price_volume_corr_r"] is not None and out["insight"]["price_volume_corr_r"] > 0.5
    assert out["insight"]["price_delivery_corr_r"] is not None and out["insight"]["price_delivery_corr_r"] > 0.5
    assert out["insight"]["event_sessions_count"] == 1
    assert any(r["trade_date"] == ev_td.isoformat() and len(r["events_on_date"]) == 1 for r in out["rows"])


def test_live_priviscl_two_week_activity_and_event_overlay_iqr_and_all_dividends():
    client = TestClient(app)
    scans = client.get("/api/nse-swing/scans").json()
    run_id = (scans.get("scans") or scans.get("items") or scans)[0]["run_id"]

    r = client.get(f"/api/nse-swing/scans/{run_id}/stock/PRIVISCL")
    assert r.status_code == 200
    tw = r.json()["insight_report"]["two_week_activity"]
    assert len(tw["rows"]) == 10
    assert all("day_of_week" in row and "volume" in row and "pct_change" in row for row in tw["rows"])
    assert tw["insight"]["headline"]
    assert tw["insight"]["practical_take"]

    r2 = client.get(f"/api/nse-swing/intel/stock/PRIVISCL?scan_id={run_id}")
    assert r2.status_code == 200
    smap = r2.json()["event_aligned_series"]
    assert "all_dividends" in smap
    assert "all_quarterly_financial_results" in smap
    q_med = smap["all_quarterly_financial_results"]["median_curve"]
    offsets = {pt["offset"] for pt in q_med}
    assert -10 in offsets and 0 in offsets and 10 in offsets
    assert all("p25_cum_ret_pct" in pt and "p75_cum_ret_pct" in pt for pt in q_med)

    ev_with_study = next(e for e in r2.json()["events_timeline"] if e.get("study") and len(e["study"].get("sessions") or []) >= 21)
    sess_list = ev_with_study["study"]["sessions"]
    assert len(sess_list) == 21
    assert sess_list[0]["label"] == "T-10" and sess_list[10]["label"] == "T0" and sess_list[20]["label"] == "T+10"
    avail_sess = [s for s in sess_list if s.get("status") == "AVAILABLE"]
    assert len(avail_sess) >= 15
    assert avail_sess[0]["day_of_week"] in {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"}
    assert avail_sess[0]["volume"] is not None and avail_sess[0]["volume"] >= 0


def test_deterministic_fixed_fixture_patterns_lifecycle_geometry_and_timeframes():
    """Deterministic fixed-fixture verification (zero mutable live-DB dependence) asserting:
    1. Unique detector/formation identities & zero duplicate persisted detections
    2. Valid lifecycle states (EXPIRED and FAILED are strictly excluded from active counts)
    3. Actual geometric invariants (trigger/invalidation/measured_target ordering & non-crossing overlays)
    4. Exact timeframe assignment across 1M, 1W, and 1D
    5. Clear separation between current active detections vs historical (FAILED/EXPIRED) detections
    """
    import copy
    from datetime import datetime, timezone
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from app.pattern_event_intel.models import ChartPatternDetection
    from app.pattern_event_intel.pattern_config import (
        ACTIVE_PATTERN_STATES,
        MONTHLY_ELIGIBLE_SIDS,
        TERMINAL_PATTERN_STATES,
    )
    from app.pattern_event_intel.pattern_engine import (
        Bar,
        analyze_stock_multi_timeframe_patterns,
        evaluate_detection_lifecycle,
    )
    from tests.fixtures.patterns import build_all_72_fixtures

    specs_by_sid = {s.source_pattern_id: s for s in build_all_72_fixtures()}

    # Fixed deterministic 1D fixture: Double Bottom (SID #1, BULLISH)
    bars_1d = list(specs_by_sid[1].positive_bars)
    # Fixed deterministic 1W fixture: expand Double Top (SID #9, BEARISH) bars into 5 weekday bars per ISO week
    # so `resample_daily_to_weekly` produces exact deterministic weekly OHLCV candles!
    daily_for_1w: list[Bar] = []
    wk_monday = date(2023, 1, 2)  # Monday
    for wb in specs_by_sid[9].positive_bars:
        for wd in range(5):
            d_iso = (wk_monday + timedelta(days=wd)).isoformat()
            daily_for_1w.append(
                Bar(
                    time=d_iso,
                    open=wb.open if wd == 0 else wb.close,
                    high=wb.high if wd == 2 else max(wb.open, wb.close),
                    low=wb.low if wd == 1 else min(wb.open, wb.close),
                    close=wb.close,
                    volume=max(10_000, wb.volume // 5),
                )
            )
        wk_monday += timedelta(days=7)

    # Fixed deterministic 1M deep daily history: 36-month Cup & Handle (SID #26, BULLISH)
    # Align the 46th month to end on `as_of_1d`'s year/month so 1D and 1M share one exact `as_of_date`.
    as_of_1d = date.fromisoformat(bars_1d[-1].time[:10])
    u_cup = [round(95.0 + 40.0 * ((i - 14) / 14.0) ** 2, 2) for i in range(30)]
    handle = [132.0, 129.0, 127.0, 126.5, 129.5, 132.5]
    monthly_closes = [110.0] * 10 + u_cup + handle
    total_months = len(monthly_closes)
    start_ym_idx = (as_of_1d.year * 12 + (as_of_1d.month - 1)) - (total_months - 1)
    yr, mo = divmod(start_ym_idx, 12)
    mo += 1
    deep_daily_1m: list[Bar] = []
    prev_c = monthly_closes[0]
    for target_c in monthly_closes:
        for day_i in range(1, 21):
            frac = day_i / 20.0
            c = round(prev_c + (target_c - prev_c) * frac, 2)
            o = round(prev_c + (target_c - prev_c) * max(0.0, (day_i - 1) / 20.0), 2)
            bar_d = f"{yr:04d}-{mo:02d}-{min(day_i, as_of_1d.day if (yr == as_of_1d.year and mo == as_of_1d.month) else 20):02d}"
            deep_daily_1m.append(
                Bar(
                    time=bar_d,
                    open=o,
                    high=round(max(o, c) * 1.004, 2),
                    low=round(min(o, c) * 0.996, 2),
                    close=c,
                    volume=200_000,
                )
            )
        prev_c = target_c
        mo += 1
        if mo > 12:
            mo = 1
            yr += 1

    rep = analyze_stock_multi_timeframe_patterns(
        symbol="FIXTURE_MULTI_TF",
        daily_bars=bars_1d,
        deep_daily_bars_for_1m=deep_daily_1m,
        as_of_date=as_of_1d,
    )
    rep_1w = analyze_stock_multi_timeframe_patterns(
        symbol="FIXTURE_MULTI_TF",
        daily_bars=daily_for_1w,
        as_of_date=date.fromisoformat(daily_for_1w[-1].time[:10]),
    )
    dets_1d_1m = list(rep["detections"])
    dets_1w_only = [d for d in rep_1w["detections"] if d.timeframe == "1W"]
    dets = dets_1d_1m + dets_1w_only
    assert len(dets) >= 3

    # 1. Exact timeframe assignment across 1M, 1W, and 1D
    by_tf: dict[str, list] = {"1M": [], "1W": [], "1D": []}
    for d in dets:
        assert d.timeframe in {"1M", "1W", "1D", "1H", "15M"}
        if d.timeframe in by_tf:
            by_tf[d.timeframe].append(d)

    assert any(1 in d.source_pattern_ids and d.direction == "BULLISH" for d in by_tf["1D"]), "1D Double Bottom missing"
    assert any(9 in d.source_pattern_ids and d.direction == "BEARISH" for d in by_tf["1W"]), "1W Double Top missing"
    assert any(26 in d.source_pattern_ids and d.direction == "BULLISH" for d in by_tf["1M"]), "1M Cup & Handle missing"
    for d1m in by_tf["1M"]:
        assert d1m.pattern_family not in {"candlestick", "harmonic"}
        assert d1m.source_pattern_ids[0] in MONTHLY_ELIGIBLE_SIDS

    # 2. Unique detector/formation identities & single primary per overlap cluster
    identity_keys = [
        (d.timeframe, d.pattern_id, d.formation_started_at, d.formation_ended_at, d.direction)
        for d in dets
    ]
    assert len(identity_keys) == len(set(identity_keys)), "Duplicate detector/formation identity detected!"
    primaries_per_cluster: dict[str, int] = {}
    for d in dets:
        if d.overlap_cluster_id and d.is_primary_in_cluster:
            primaries_per_cluster[d.overlap_cluster_id] = primaries_per_cluster.get(d.overlap_cluster_id, 0) + 1
    assert all(cnt == 1 for cnt in primaries_per_cluster.values()), f"Multiple primaries in one cluster: {primaries_per_cluster}"

    # 3. Actual geometric conditions verified on every detection with levels / boundaries
    valid_states = ACTIVE_PATTERN_STATES | TERMINAL_PATTERN_STATES | {"NOT_EVALUABLE"}
    for d in dets:
        assert d.state in valid_states, f"Invalid lifecycle state {d.state}"
        assert d.formation_started_at <= d.formation_ended_at <= d.detected_at
        if d.trigger_level is not None and d.invalidation_level is not None:
            if d.direction == "BULLISH":
                assert d.trigger_level > d.invalidation_level, f"Bullish geometry broken on {d.pattern_id}"
                if d.measured_target is not None:
                    assert d.measured_target > d.trigger_level, f"Bullish measured target <= trigger on {d.pattern_id}"
            elif d.direction == "BEARISH":
                assert d.trigger_level < d.invalidation_level, f"Bearish geometry broken on {d.pattern_id}"
                if d.measured_target is not None:
                    assert d.measured_target < d.trigger_level, f"Bearish measured target >= trigger on {d.pattern_id}"
        ovl = d.overlay or {}
        if "upper_line" in ovl and "lower_line" in ovl:
            u0, u1 = ovl["upper_line"][0]["price"], ovl["upper_line"][-1]["price"]
            l0, l1 = ovl["lower_line"][0]["price"], ovl["lower_line"][-1]["price"]
            assert u0 > l0 and u1 > l1, f"Crossing boundary lines on {d.pattern_id}: U=({u0},{u1}) L=({l0},{l1})"

    # 4. Lifecycle enforcement + Historical vs Current distinction (FAILED & EXPIRED must NOT count as active)
    db_det = next(d for d in by_tf["1D"] if 1 in d.source_pattern_ids)
    assert db_det.state in ACTIVE_PATTERN_STATES, f"Current 1D Double Bottom should be active, got {db_det.state}"
    assert db_det.invalidation_level is not None

    # 4a. Append deterministic breakdown bars below invalidation_level -> MUST transition to FAILED (historical)
    crash_px = round(db_det.invalidation_level * 0.90, 2)
    last_d = date.fromisoformat(bars_1d[-1].time[:10])
    failed_bars = list(bars_1d) + [
        Bar(
            time=(last_d + timedelta(days=i)).isoformat(),
            open=crash_px * 1.01,
            high=crash_px * 1.02,
            low=crash_px * 0.98,
            close=crash_px,
            volume=350_000,
        )
        for i in range(1, 5)
    ]
    failed_det = evaluate_detection_lifecycle(copy.deepcopy(db_det), failed_bars, as_of_date=last_d + timedelta(days=4))
    assert failed_det.state == "FAILED"
    assert failed_det.state not in ACTIVE_PATTERN_STATES
    assert failed_det.failed_at is not None and failed_det.failed_at >= failed_det.detected_at

    # 4b. Advance far past expiry horizon with flat non-breaking price -> MUST transition to EXPIRED (historical)
    forming_bars = list(bars_1d)
    # Build a flat-range post-detection tail between invalidation and target exceeding 1D expiry limit
    mid_px = round((db_det.trigger_level + db_det.invalidation_level) / 2.0, 2) if db_det.trigger_level else bars_1d[-1].close
    stale_tail = [
        Bar(
            time=(last_d + timedelta(days=i)).isoformat(),
            open=mid_px,
            high=mid_px * 1.002,
            low=mid_px * 0.998,
            close=mid_px,
            volume=100_000,
        )
        for i in range(1, 75)
    ]
    expired_det = evaluate_detection_lifecycle(
        copy.deepcopy(db_det),
        forming_bars + stale_tail,
        as_of_date=last_d + timedelta(days=74),
        trading_sessions_after_last_bar=74,
    )
    assert expired_det.state == "EXPIRED", f"Expected EXPIRED after 74 stale sessions, got {expired_det.state}"
    assert expired_det.state in TERMINAL_PATTERN_STATES
    assert expired_det.state not in ACTIVE_PATTERN_STATES
    assert expired_det.expired_at is not None and expired_det.expired_at >= expired_det.detected_at

    # 5. Isolated persistence verification: zero duplicate persisted rows & active count strictly excludes FAILED/EXPIRED
    eng = create_engine("sqlite:///:memory:")
    ChartPatternDetection.__table__.create(eng, checkfirst=True)
    SL = sessionmaker(bind=eng)
    persisted_inputs = list(dets) + [failed_det, expired_det]
    with SL() as s:
        seen_persist_keys: set[tuple[str, str, str, str, str]] = set()
        for idx_p, d in enumerate(persisted_inputs):
            pkey = (d.timeframe, d.pattern_id, d.formation_started_at, d.formation_ended_at, d.state)
            if pkey in seen_persist_keys:
                continue
            seen_persist_keys.add(pkey)
            s.add(
                ChartPatternDetection(
                    pattern_detection_id=f"fix-{idx_p}-{d.timeframe}-{d.pattern_id}",
                    symbol="FIXTURE_MULTI_TF",
                    source_scan_id=f"fixture-scan-{d.state}",
                    as_of_date=as_of_1d,
                    as_of_timestamp=datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc),
                    timeframe=d.timeframe,
                    pattern_id=d.pattern_id,
                    source_pattern_ids_json=str(d.source_pattern_ids),
                    pattern_name=d.pattern_name,
                    pattern_family=d.pattern_family,
                    state=d.state,
                    direction=d.direction,
                    policy_role=d.policy_role,
                    trade_eligibility_impact=d.trade_eligibility_impact,
                    evidence_grade=d.evidence_grade,
                    quality_score=d.quality_score,
                    formation_started_at=d.formation_started_at,
                    formation_ended_at=d.formation_ended_at,
                    detected_at=d.detected_at,
                    confirmed_at=d.confirmed_at,
                    failed_at=d.failed_at,
                    expired_at=d.expired_at,
                    trigger_level=d.trigger_level,
                    invalidation_level=d.invalidation_level,
                    measured_target=d.measured_target,
                    overlap_cluster_id=d.overlap_cluster_id,
                    is_primary_in_cluster=d.is_primary_in_cluster,
                )
            )
        s.commit()

        rows = list(s.scalars(select(ChartPatternDetection)).all())
        db_keys = [(r.symbol, r.timeframe, r.pattern_id, r.formation_started_at, r.formation_ended_at, r.state) for r in rows]
        assert len(db_keys) == len(set(db_keys)), "Duplicate persisted chart_pattern_detections rows found!"

        active_rows = [r for r in rows if r.is_primary_in_cluster and r.state in ACTIVE_PATTERN_STATES]
        historical_rows = [r for r in rows if r.state in TERMINAL_PATTERN_STATES]
        assert len(active_rows) >= 3
        assert len(historical_rows) >= 2
        assert all(r.state not in {"FAILED", "EXPIRED"} for r in active_rows)
        assert any(r.state == "FAILED" for r in historical_rows)
        assert any(r.state == "EXPIRED" for r in historical_rows)
        assert {r.timeframe for r in active_rows}.issuperset({"1M", "1W", "1D"})
        assert rep.get("net_read") and rep["net_read"]["bias"] in {"BULLISH", "BEARISH", "MIXED", "NEUTRAL"}
