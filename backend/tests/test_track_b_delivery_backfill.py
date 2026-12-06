"""Track B — Historical NSE Delivery Backfill, Zero-Lookahead Delivery Features & H09 Before/After Tests."""
from __future__ import annotations

from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.main import app
from app.quant_research.delivery_backfill import (
    VERIFIED_NSE_SYMBOL_ALIASES,
    compute_delivery_intelligence_features,
)


def _sample_bars(n: int = 30, start: date = date(2025, 1, 1)) -> list[dict]:
    bars = []
    cur = start
    price = 100.0
    for i in range(n):
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        price = round(price * (1.01 if i % 3 != 0 else 0.995), 2)
        bars.append({"trade_date": cur, "close": price, "volume": 100_000 + i * 1000})
        cur += timedelta(days=1)
    return bars


def test_delivery_intelligence_features_zero_lookahead_and_no_forward_fill():
    bars = _sample_bars(30)
    # Populate first 25 sessions cleanly; leave last session MISSING to verify zero forward-fill!
    deliv_map = {
        bars[i]["trade_date"]: {"delivery_pct": 40.0 + (i % 5) * 2.0}
        for i in range(25)
    }

    # 1. Missing delivery on as_of_date -> MUST return NOT_EVALUABLE (never forward-filled, never 0!)
    missing_d = bars[26]["trade_date"]
    res_miss = compute_delivery_intelligence_features(bars, deliv_map, missing_d)
    assert res_miss["available"] is False
    assert res_miss["status"] == "NOT_EVALUABLE"
    assert "current_delivery_pct" not in res_miss

    # 2. Construct explicit positive-price delivery expansion on bars[24] (strictly prior 20d median excludes today!)
    target_d = bars[24]["trade_date"]
    bars[24]["close"] = round(bars[23]["close"] * 1.03, 2)  # +3% up day
    deliv_map[target_d] = {"delivery_pct": 72.0}  # well above ~44% prior median -> ratio >= 1.5x
    # Add future dates AFTER target_d with extreme 99% values to verify ZERO lookahead!
    deliv_map[bars[28]["trade_date"]] = {"delivery_pct": 99.9}
    deliv_map[bars[29]["trade_date"]] = {"delivery_pct": 99.9}

    res_ok = compute_delivery_intelligence_features(bars, deliv_map, target_d)
    assert res_ok["available"] is True
    assert res_ok["status"] == "AVAILABLE"
    assert res_ok["current_delivery_pct"] == 72.0
    assert res_ok["avg_5d_delivery_pct"] is not None and res_ok["avg_5d_delivery_pct"] < 55.0
    assert res_ok["avg_10d_delivery_pct"] is not None and res_ok["avg_10d_delivery_pct"] < 55.0
    assert res_ok["avg_20d_delivery_pct"] is not None and res_ok["avg_20d_delivery_pct"] < 55.0
    assert res_ok["own_prior_20d_median_pct"] == 44.0
    assert res_ok["delivery_ratio_vs_baseline"] > 1.5
    assert res_ok["positive_price_delivery_expansion"] is True
    assert res_ok["negative_price_delivery_distribution"] is False
    assert res_ok["persistence_above_baseline_days"] >= 1


def test_delivery_intelligence_divergence_and_distribution_flags():
    bars = _sample_bars(26)
    deliv_map = {bars[i]["trade_date"]: {"delivery_pct": 50.0} for i in range(25)}
    d_last = bars[24]["trade_date"]

    # High volume + positive price + LOW delivery (<0.85x baseline) -> Price-Volume-Delivery divergence!
    bars[24]["close"] = round(bars[23]["close"] * 1.02, 2)
    bars[24]["volume"] = 500_000
    deliv_map[d_last] = {"delivery_pct": 30.0}
    res_div = compute_delivery_intelligence_features(bars, deliv_map, d_last)
    assert res_div["price_volume_delivery_divergence"] is True
    assert res_div["positive_price_delivery_expansion"] is False

    # Negative price + high delivery (>=1.20x baseline) -> Negative-price high-delivery distribution!
    bars[24]["close"] = round(bars[23]["close"] * 0.97, 2)
    deliv_map[d_last] = {"delivery_pct": 70.0}
    res_dist = compute_delivery_intelligence_features(bars, deliv_map, d_last)
    assert res_dist["negative_price_delivery_distribution"] is True


def test_verified_official_nse_rename_aliases():
    for old_s, new_s in (
        ("ZOMATO", "ETERNAL"),
        ("AMIORG", "ACUTAAS"),
        ("TRIL", "TARIL"),
        ("GET&D", "GVT&D"),
        ("ITDCEM", "CEMPRO"),
        ("CENTURYTEX", "ABREL"),
        ("LTIM", "LTM"),
        ("ICICIPRULI", "ICICILIFE"),
        ("HBLPOWER", "HBLENGINE"),
    ):
        assert VERIFIED_NSE_SYMBOL_ALIASES.get(old_s) == new_s


def test_live_track_b_delivery_coverage_and_h09_before_after_api():
    client = TestClient(app)

    r_cov = client.get("/api/nse-swing/quant-lab/delivery-coverage")
    assert r_cov.status_code == 200
    d = r_cov.json()
    s = d["summary"]

    assert s["total_universe_constituents"] == 501
    assert s["distinct_delivery_sessions"] >= 750
    assert s["total_delivery_rows"] >= 340_000
    assert s["duplicate_symbol_date_pairs"] == 0
    assert s["invalid_quantity_rows_in_db"] == 0
    assert s["independent_verification_passed"] == 10
    assert s["independent_verification_total"] == 10
    assert s["constituents_complete_ge_98pct"] >= 450

    # Verify immutable before/after H09 experiment history preserved (never overwrote v1!)
    assert d["experiments_count"] >= 2
    h09_c2c = [r for r in d["h09_before_after"] if r["entry_basis"] == "CLOSE_TO_CLOSE"]
    assert len(h09_c2c) >= 2
    assert h09_c2c[0]["sample_dates"] <= 30 and h09_c2c[0]["verdict"] == "DATA_INSUFFICIENT"
    assert h09_c2c[-1]["sample_dates"] >= 500
    assert h09_c2c[-1]["verdict"] != "DATA_INSUFFICIENT"

    # Verify per-symbol zero-lookahead delivery features endpoint
    r_feat = client.get("/api/nse-swing/quant-lab/delivery-features/RELIANCE")
    assert r_feat.status_code == 200
    f = r_feat.json()
    assert f["available"] is True
    assert f["total_delivery_sessions_stored"] >= 750
    assert f["current_delivery_pct"] is not None
    assert f["own_prior_20d_median_pct"] is not None
    assert f["delivery_ratio_vs_baseline"] is not None

    # Verify frozen 501 forward paper log remained completely untouched
    r_ov = client.get("/api/nse-swing/quant-lab/overview")
    assert r_ov.status_code == 200
    assert r_ov.json()["forward_log"]["total_rows"] == 501
