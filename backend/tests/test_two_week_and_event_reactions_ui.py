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


def test_live_72_patterns_and_multi_range_chart_1m_to_max():
    client = TestClient(app)
    r = client.get("/api/nse-swing/intel/stock/APOLLOTYRE")
    assert r.status_code == 200
    body = r.json()
    # P0-P4 strict lifecycle + geometry pruning keeps APOLLOTYRE clean & non-bloated (active primaries across 5 TFs)
    assert 1 <= body["total_patterns_detected"] <= 25
    assert len(body["pattern_catalogue_72"]) == 72
    assert any(p["status_on_stock"] == "DETECTED" for p in body["pattern_catalogue_72"])
    assert len(body["patterns_by_timeframe"]["1D"]) >= 1
    assert len(body["patterns_by_timeframe"]["1W"]) >= 1
    assert len(body["patterns_by_timeframe"]["1M"]) >= 1
    assert body.get("net_read") and body["net_read"]["bias"] in {"BULLISH", "BEARISH", "MIXED", "NEUTRAL"}

    prev_days = 0
    for rng, expected_res in (("1M", {"1D"}), ("3M", {"1D"}), ("6M", {"1D"}), ("1Y", {"1D"}), ("3Y", {"1W"}), ("5Y", {"1W"}), ("MAX", {"1W", "1M"})):
        cr = client.get(f"/api/nse-swing/intel/stock/APOLLOTYRE/chart?range={rng}")
        assert cr.status_code == 200
        cj = cr.json()
        assert cj["range"] == rng
        assert cj["candle_resolution"] in expected_res
        assert cj["bars_count"] >= 10
        assert cj["trading_days_count"] >= prev_days
        if rng == "MAX":
            assert cj.get("seam_audit") and cj["seam_audit"]["overlap_days"] >= 10
            assert cj["seam_audit"]["max_divergence_pct"] <= 0.5
        prev_days = cj["trading_days_count"]
