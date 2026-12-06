"""Unit & Live PostgreSQL 16 Integration Tests for Quantitative Research Lab (Migration v16).

Covers:
1. Econometric primitives: Newey-West HAC autocorrelation adjustment, tie-safe Spearman Rank IC,
   Benjamini-Hochberg FDR monotonicity, and Bailey-López de Prado Deflated Sharpe Ratio (DSR).
2. Exact statutory NSE delivery Cost-to-R viability matrix (Upstox vs Zerodha at ₹1L slot).
3. Live PG16 Quant Research Lab API contracts (`/overview`, `/deciles`, `/regime-matrix`,
   `/cost-drag`, `/hypotheses`, `/parity-audit`, `/forward-log`), cache HIT/304 behavior,
   8/8 exact feature calculation parity, 22 pre-registered hypotheses, 501 frozen forward-only
   holdout rows, and zero live broker order routes.
"""
from __future__ import annotations

import math
from datetime import date

from fastapi.testclient import TestClient

from app.main import app
from app.quant_research.decile_engine import HYPOTHESIS_CATALOGUE, compute_cost_drag_matrix
from app.quant_research.stats_math import (
    assign_cross_sectional_deciles,
    benjamini_hochberg_fdr,
    deflated_sharpe_ratio_prob,
    newey_west_mean_tstat,
    spearman_rank_ic,
)


def test_newey_west_hac_penalizes_overlapping_autocorrelation():
    # Positively autocorrelated overlapping 5D-like return series
    base = [1.0, 1.1, 1.2, 0.9, 0.8, 0.4, 0.2, 0.1, -0.2, -0.4, -0.5, -0.3, 0.0, 0.3, 0.6, 0.9, 1.1, 1.0, 0.7, 0.5] * 4
    nw0 = newey_west_mean_tstat(base, max_lag=0)
    nw5 = newey_west_mean_tstat(base, max_lag=5)
    assert nw0["mean"] == nw5["mean"]
    assert nw5["nw_se"] > nw0["nw_se"]  # HAC standard error strictly larger under positive autocorrelation
    assert abs(nw5["t_stat"]) < abs(nw0["t_stat"])
    assert nw5["ci_low"] < nw5["mean"] < nw5["ci_high"]


def test_spearman_bh_fdr_dsr_and_deciles():
    assert abs((spearman_rank_ic([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], [10, 9, 8, 7, 6, 5, 4, 3, 2, 1]) or 0) + 1.0) < 1e-9
    # Tie-safe Spearman
    ic_tie = spearman_rank_ic([1, 1, 2, 2, 3, 3, 4, 4, 5, 5], [1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
    assert ic_tie is not None and ic_tie > 0.95

    fdr = benjamini_hochberg_fdr([("h1", 0.002), ("h2", 0.03), ("h3", 0.40), ("h4", None)])
    assert fdr["h1"] <= fdr["h2"] <= fdr["h3"] <= 1.0
    assert fdr["h4"] is None

    # Deflated Sharpe Ratio must strictly penalize higher multiple-testing trial counts
    dsr_1 = deflated_sharpe_ratio_prob(sr_non_annual=0.18, n_obs=120, skew=0.0, kurtosis=3.0, n_trials=1)
    dsr_22 = deflated_sharpe_ratio_prob(sr_non_annual=0.18, n_obs=120, skew=0.0, kurtosis=3.0, n_trials=22)
    assert dsr_1 is not None and dsr_22 is not None
    assert dsr_1 > dsr_22

    decs = assign_cross_sectional_deciles({f"S{i:02d}": float(i) for i in range(100)})
    assert len(decs) == 100
    assert decs["S00"] == 1 and decs["S99"] == 10
    assert sum(1 for v in decs.values() if v == 10) == 10


def test_statutory_cost_drag_matrix_upstox_and_zerodha():
    m = compute_cost_drag_matrix(date(2026, 12, 4))
    u100 = m["reference_100k_costs"]["UPSTOX"]
    z100 = m["reference_100k_costs"]["ZERODHA"]
    assert 0.35 <= u100["round_trip_total_pct"] <= 0.45
    assert z100["round_trip_total_pct"] < u100["round_trip_total_pct"]

    by_stop = {r["stop_distance_pct"]: r for r in m["stop_distance_rows"]}
    # At 0.35% stop (inside current prod band), friction eats >100% of 1R!
    assert by_stop[0.35]["profiles"]["UPSTOX"]["100k"]["cost_to_r_pct"] > 100.0
    assert by_stop[0.35]["profiles"]["UPSTOX"]["100k"]["viability"] == "UNVIABLE_COST_EATS_OVER_50PCT_R"
    # At 2.00% stop, friction drops below 20% of 1R
    assert by_stop[2.00]["profiles"]["UPSTOX"]["100k"]["cost_to_r_pct"] < 20.0
    # At 3.50% stop, friction is low (<15% of 1R)
    assert by_stop[3.50]["profiles"]["UPSTOX"]["100k"]["viability"] == "LOW_FRICTION_LT_15PCT_R"


def test_quant_research_lab_live_api_contracts_parity_and_forward_holdout():
    client = TestClient(app)

    r_ov = client.get("/api/nse-swing/quant-lab/overview")
    assert r_ov.status_code == 200
    ov = r_ov.json()
    assert ov["has_experiment"] is True
    assert ov["total_stock_days"] >= 350_000
    assert ov["valid_stock_days"] >= 250_000
    assert ov["hypotheses_registered"] == len(HYPOTHESIS_CATALOGUE) == 22
    assert ov["parity_summary"]["stocks_audited"] == 8
    assert ov["parity_summary"]["stocks_exact_parity"] == 8
    assert ov["forward_log"]["total_rows"] >= 501
    assert "DISCOVERY_BURNED_HOLDOUT" in ov["holdout_disclosure"]

    # Cache HIT & 304 ETag check
    etag = r_ov.headers.get("etag")
    r_ov2 = client.get("/api/nse-swing/quant-lab/overview")
    assert r_ov2.status_code == 200
    assert r_ov2.headers.get("x-cache") == "HIT"
    if etag:
        r_304 = client.get("/api/nse-swing/quant-lab/overview", headers={"If-None-Match": etag})
        assert r_304.status_code == 304

    # Deciles endpoint across 1D/3D/5D and both entry bases
    for h in (1, 3, 5):
        for eb in ("CLOSE_TO_CLOSE", "NEXT_OPEN_TO_CLOSE"):
            r_dec = client.get(f"/api/nse-swing/quant-lab/deciles?horizon={h}&entry_basis={eb}")
            assert r_dec.status_code == 200
            js = r_dec.json()
            assert js["count"] == 22
            h01 = next(x for x in js["rows"] if x["hypothesis_code"] == "H01_PROD_SCORE_90PT_TECH")
            assert len(h01["deciles"]) == 10
            assert len(h01["walk_forward_folds"]) == 4

    # Regime matrix, cost-drag, hypothesis registry, parity audit & forward log
    r_reg = client.get("/api/nse-swing/quant-lab/regime-matrix")
    assert r_reg.status_code == 200 and len(r_reg.json()["rows"]) >= 30

    r_cd = client.get("/api/nse-swing/quant-lab/cost-drag")
    assert r_cd.status_code == 200 and len(r_cd.json()["stop_distance_rows"]) == 9

    r_hyp = client.get("/api/nse-swing/quant-lab/hypotheses")
    assert r_hyp.status_code == 200 and r_hyp.json()["count"] == 22
    assert all(len(x["spec_sha256"]) == 64 for x in r_hyp.json()["rows"])

    r_par = client.get("/api/nse-swing/quant-lab/parity-audit")
    assert r_par.status_code == 200
    par = r_par.json()
    assert par["stocks_exact_parity"] == 8
    assert par["max_abs_diffs"]["close"] == 0.0
    assert par["max_abs_diffs"]["ema_20"] == 0.0
    assert par["max_abs_diffs"]["ret_5d_pct"] == 0.0

    r_fwd = client.get("/api/nse-swing/quant-lab/forward-log?decile=10&page=1&page_size=20")
    assert r_fwd.status_code == 200
    fwd = r_fwd.json()
    assert fwd["total"] >= 45
    assert all(x["score_decile"] == 10 for x in fwd["rows"])

    # Verify zero live broker order routes exist on the FastAPI app
    paths = [getattr(r, "path", "") for r in app.routes]
    assert not any("place-order" in p or "broker-order" in p or "/orders/live" in p for p in paths)
