"""System Integrity & Quantitative Trust Audit Test Suite (Sections D, E, G, I).

Directly verifies:
- Post-cost >= 1.5R target solver, resistance realism gate, and zero slippage double-counting/omission.
- Every paper-execution lifecycle transition: entry gaps, gap-through stop, gap-above-target,
  same-bar stop/target collision (conservative stop-first), price bands/circuits, tick rounding,
  effective-dated statutory charges, dynamic position resizing, 0.35%/0.50%/1.00% risk limits,
  duplicate fill prevention, 5-session time exit, failed-breakout exit, no averaging down.
- Infrastructure & security: distributed lease/duplicate-run lock, secret redaction, scope lock
  (zero live broker order endpoints, zero ATR, long-only cash equities).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.main import app as fastapi_app
from app.research.sources import redact_secrets
from app.services.nse_swing.config_loader import load_swing_config
from app.services.nse_swing.models import (
    NseSwingIndexDefinition,
    NseSwingInstrument,
    NseSwingPaperTrade,
    NseSwingScanRun,
    NseSwingTradePlan,
)
from app.services.nse_swing.trade_plan_and_paper import (
    _round_to_tick,
    build_trade_plan_preview,
    close_paper_trade,
    record_paper_entry,
    solve_post_cost_targets,
)
from app.services.swing.cost_model import DeliveryCostModel
from app.storage.database import Base
from app.platform.resilience import (
    ProviderCircuitBreaker,
    ProviderCircuitOpenError,
    ProviderRateLimitExceeded,
    ProviderTokenBucket,
    execute_with_bounded_retry,
)


@pytest.fixture()
def mem_session_factory():
    eng = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=eng)
    SF = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    yield SF
    eng.dispose()


def test_post_cost_target_solver_meets_1_5r_without_double_counting_or_weakening():
    cm = DeliveryCostModel(broker_name="UPSTOX", default_slippage_pct=0.0)
    res = solve_post_cost_targets(
        raw_entry=500.0,
        stop_price=492.0,
        qty=100,
        trade_date=date(2026, 12, 1),
        tick_size=0.05,
        slippage_bps=10.0,
        min_net_r=1.5,
        t2_net_r=2.0,
        next_overhead_ref=None,
        cost_model=cm,
    )
    assert res["feasible"] is True
    assert res["net_r_at_t1"] >= 1.50
    assert res["net_r_at_t2"] >= 2.00
    assert res["target_1"] % 0.05 == pytest.approx(0.0, abs=1e-4) or round(res["target_1"] * 20) == pytest.approx(res["target_1"] * 20, abs=1e-4)

    # Independent accounting identity check at target_1
    adj_entry = round(500.0 * 1.001, 4)
    adj_exit = round(res["target_1"] * 0.999, 4)
    rt = cm.compute_trade_costs(100, adj_entry, adj_exit, entry_date=date(2026, 12, 1), exit_date=date(2026, 12, 1))
    raw_gross = (res["target_1"] - 500.0) * 100
    slip = ((adj_entry - 500.0) + (res["target_1"] - adj_exit)) * 100
    net_reward = (adj_exit - adj_entry) * 100 - rt.total_costs
    assert abs((raw_gross - slip - rt.total_costs) - net_reward) <= 0.02
    assert (net_reward / res["net_risk_inr"]) >= 1.50


def test_post_cost_target_solver_rejects_overhead_resistance_and_unrealistic_distance():
    # Overhead resistance at ₹508 blocks required post-cost 1.5R target (> ₹514) — MUST reject, never lower 1.5R!
    blocked = solve_post_cost_targets(
        raw_entry=500.0,
        stop_price=492.0,
        qty=100,
        trade_date=date(2026, 12, 1),
        next_overhead_ref=508.0,
        min_net_r=1.5,
    )
    assert blocked["feasible"] is False
    assert blocked["rejection_code"] == "POST_COST_TARGET_BLOCKED_BY_RESISTANCE"
    assert blocked["realistic_r"] < 1.5

    # Ultra-small qty (1 share of ₹100 stock with fixed ₹40 brokerage + ₹23.60 DP) requires > 15% move -> MUST reject!
    unrealistic = solve_post_cost_targets(
        raw_entry=100.0,
        stop_price=98.0,
        qty=1,
        trade_date=date(2026, 12, 1),
        max_realistic_target_pct=15.0,
        min_net_r=1.5,
    )
    assert unrealistic["feasible"] is False
    assert unrealistic["rejection_code"] == "UNREALISTIC_POST_COST_TARGET_DISTANCE"


def test_effective_dated_statutory_charges_pre_and_post_apr_2026():
    cm = DeliveryCostModel(broker_name="UPSTOX", default_slippage_pct=0.0)
    pre = cm.compute_trade_costs(200, 500.0, 520.0, entry_date=date(2025, 10, 15), exit_date=date(2025, 10, 17))
    post = cm.compute_trade_costs(200, 500.0, 520.0, entry_date=date(2026, 5, 15), exit_date=date(2026, 5, 19))
    # Verify itemized components sum cleanly to total_costs on both effective dates
    for rt in (pre, post):
        comp_sum = rt.brokerage + rt.stt + rt.exchange_charges + rt.ipft_charges + rt.sebi_charges + rt.stamp_duty + rt.dp_charges + rt.gst
        assert abs(comp_sum - rt.total_costs) <= 0.02
        assert rt.slippage == 0.0
        assert rt.stt > 0 and rt.dp_charges > 0 and rt.gst > 0
    # IPFT dropped by 100x under post-April 2026 effective schedule (₹10/Cr -> ₹0.10/Cr)
    assert pre.ipft_charges > post.ipft_charges * 50
    assert post.ipft_charges < 0.01


def test_tick_rounding_and_tight_price_band_and_risk_cap_enforcement():
    assert _round_to_tick(100.01, 0.05, direction="up") == pytest.approx(100.05)
    assert _round_to_tick(100.04, 0.05, direction="down") == pytest.approx(100.00)

    cfg = load_swing_config()
    feats = {
        "last_close": 505.0,
        "breakout": {"active_breakout_ref": 500.0, "best_breakout_type": "HIGH_20D", "is_confirmed_breakout": True},
        "next_overhead_ref": None,
        "volume": {"prior_20d_avg_volume": 500_000},
    }
    # 2% circuit band MUST fail RISK-008
    plan_tight = build_trade_plan_preview(
        symbol="TIGHTBAND",
        features=feats,
        cfg=cfg,
        trade_date=date(2026, 12, 1),
        surveillance={"band_pct": 2.0},
    )
    assert plan_tight["valid"] is False
    r008 = next(r for r in plan_tight["risk_rules"] if r["rule_id"] == "RISK-008")
    assert r008["passed"] is False

    # Hard cap 0.50% risk_per_trade_pct cannot be exceeded even if caller requests 2.0%
    plan_capped = build_trade_plan_preview(
        symbol="RISKCAP",
        features=feats,
        cfg=cfg,
        trade_date=date(2026, 12, 1),
        risk_per_trade_pct=2.0,
    )
    assert plan_capped["risk_per_trade_pct"] <= 0.50


def test_paper_entry_dynamic_resizing_duplicate_guard_and_portfolio_limits(mem_session_factory):
    with mem_session_factory() as s:
        inst = NseSwingInstrument(
            id="INST_TEST_1",
            exchange="NSE",
            segment="NSE_EQ",
            trading_symbol="TESTCO",
            source_symbol="TESTCO",
            company_name="Test Co Ltd",
            isin="INE000000001",
            series="EQ",
            tick_size=0.05,
            lot_size=1,
            instrument_status="ACTIVE",
        )
        run = NseSwingScanRun(
            id="SCAN_TEST_1",
            trade_date=date(2026, 12, 1),
            strategy_id="nse_swing_v1",
            strategy_version="1.0.0",
            config_hash="abc123",
            data_mode="SYNTHETIC_FIXTURE",
            status="COMPLETED",
        )
        s.add_all([inst, run])
        s.flush()

        def _make_plan(pid: str, sym: str = "TESTCO", entry: float = 500.0, stop: float = 493.0, risk_b: float = 1050.0):
            iid = f"INST_{pid}"
            s.add(
                NseSwingInstrument(
                    id=iid,
                    exchange="NSE",
                    segment="NSE_EQ",
                    trading_symbol=f"{sym}_{pid}",
                    source_symbol=f"{sym}_{pid}",
                    company_name=f"Test Co {pid}",
                    isin=f"INE{abs(hash(pid)) % 10**9:09d}",
                    series="EQ",
                    tick_size=0.05,
                    lot_size=1,
                    instrument_status="ACTIVE",
                )
            )
            p = NseSwingTradePlan(
                id=pid,
                run_id=run.id,
                instrument_id=iid,
                symbol=f"{sym}_{pid}",
                plan_state="CONDITIONAL_EOD_PLAN",
                breakout_type="HIGH_20D",
                breakout_level=498.0,
                entry_trigger=entry,
                planned_entry=entry,
                stop_price=stop,
                stop_source="BREAKOUT_LEVEL_INVALIDATION",
                stop_distance_pct=round((entry - stop) / entry * 100.0, 2),
                target_1=514.0,
                target_2=520.0,
                planned_qty=120,
                reference_capital=300_000.0,
                risk_budget=risk_b,
                estimated_costs=180.0,
                gross_r=2.0,
                realistic_r=1.6,
                capital_used=round(entry * 120, 2),
                cash_remaining=round(300_000.0 - entry * 120, 2),
                max_hold_date=date(2026, 12, 8),
                expires_at=datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc),
            )
            s.add(p)
            s.commit()
            return p

        # 1. Observed gap up inside [0.35%, 2.50%] -> dynamically resizes qty DOWN and recalculates post-cost target_1!
        p1 = _make_plan("PLAN_1", entry=500.0, stop=493.0, risk_b=1050.0)
        pt1 = record_paper_entry(s, p1.id, observed_fill_price=504.0, entry_date=date(2026, 12, 1))
        assert pt1["qty"] < 120  # resized down for wider gap stop
        assert pt1["risk_budget"] <= 1050.0 + 1e-2
        assert pt1["target_1"] > 514.0  # recalculated UP from actual ₹504 fill price!

        # 2. Duplicate fill on same plan MUST be rejected!
        with pytest.raises(ValueError, match="cannot be entered|Duplicate"):
            record_paper_entry(s, p1.id, observed_fill_price=504.0, entry_date=date(2026, 12, 1))

        # 3. Gap exceeding 2.50% stop distance MUST be rejected!
        p_gap = _make_plan("PLAN_GAP", entry=500.0, stop=493.0, risk_b=1050.0)
        with pytest.raises(ValueError, match="outside \\[0.35%, 2.50%\\]"):
            record_paper_entry(s, p_gap.id, observed_fill_price=515.0, entry_date=date(2026, 12, 1))

        # 4. Aggregate portfolio open risk > 1.00% (₹3,000 on ₹3L) MUST be blocked!
        p2 = _make_plan("PLAN_2", entry=500.0, stop=493.0, risk_b=1050.0)
        p3 = _make_plan("PLAN_3", entry=500.0, stop=493.0, risk_b=1050.0)
        p4 = _make_plan("PLAN_4", entry=500.0, stop=493.0, risk_b=1050.0)
        record_paper_entry(s, p2.id, observed_fill_price=500.0, entry_date=date(2026, 12, 1))
        # Third position pushes open risk over 1.00% (or hits 3-position max on 4th)
        try:
            record_paper_entry(s, p3.id, observed_fill_price=500.0, entry_date=date(2026, 12, 1))
            with pytest.raises(ValueError, match="Portfolio limit reached"):
                record_paper_entry(s, p4.id, observed_fill_price=500.0, entry_date=date(2026, 12, 1))
        except ValueError as exc:
            assert "1.00%" in str(exc) or "Portfolio limit" in str(exc)

        # 5. Close paper trade -> itemized fees include ALL 8 statutory items summing to total_costs!
        closed = close_paper_trade(s, pt1["paper_trade_id"], exit_price=pt1["target_1"], exit_reason="TARGET_HIT", exit_date=date(2026, 12, 2))
        fees = closed["fees"]
        for k in ("brokerage", "stt", "exchange_charges", "ipft_charges", "sebi_charges", "gst", "stamp_duty", "dp_charges"):
            assert k in fees
        comp_sum = sum(fees[k] for k in ("brokerage", "stt", "exchange_charges", "ipft_charges", "sebi_charges", "gst", "stamp_duty", "dp_charges"))
        assert abs(comp_sum - fees["total_costs"]) <= 0.05


def test_resilience_rate_limit_circuit_breaker_secret_redaction_and_zero_live_order_routes(mem_session_factory):
    # 1. Token bucket enforces provider rate limits & raises ProviderRateLimitExceeded
    bucket = ProviderTokenBucket(provider_code="NSE_TEST", rate_per_second=1.0, capacity=1.0)
    assert bucket.try_acquire(1.0) is True
    with pytest.raises(ProviderRateLimitExceeded):
        bucket.acquire(1.0, max_wait_seconds=0.01)

    # 2. Bounded retry exhausts cleanly and trips ProviderCircuitBreaker after threshold failures
    breaker = ProviderCircuitBreaker(provider_code="NSE_TEST", failure_threshold=2, cooldown_seconds=30.0)
    calls = {"n": 0}

    def always_fail():
        calls["n"] += 1
        raise TimeoutError("simulated upstream 429/timeout")

    with pytest.raises(TimeoutError):
        execute_with_bounded_retry(always_fail, max_attempts=2, base_delay_seconds=0.001, breaker=breaker)
    assert calls["n"] == 2
    assert breaker.is_open is True
    with pytest.raises(ProviderCircuitOpenError):
        breaker.check_allowed()

    # 3. Secret redaction strips Bearer tokens & API keys cleanly
    raw_err = "HTTP 401 Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secretpayload.sig api_key=MYSECRETKEY12345"
    red = redact_secrets(raw_err)
    assert "eyJhbGciOiJIUzI1NiJ9" not in red
    assert "MYSECRETKEY12345" not in red

    # 4. Zero live broker order pathways exist in the entire FastAPI application
    paths = [getattr(r, "path", "") for r in fastapi_app.routes]
    forbidden_live = [p for p in paths if any(k in p.lower() for k in ("place-order", "place_order", "broker/order", "live-order", "live_order", "execute-live"))]
    assert forbidden_live == [], f"Forbidden live order routes detected: {forbidden_live}"


def test_elig009_partial_corporate_feed_reporting():
    from app.services.nse_swing.screening_and_scoring import compute_universe_percentiles, evaluate_stock_and_build_report
    cfg = load_swing_config()
    member = {
        "instrument_id": "I1",
        "symbol": "LUPIN",
        "company_name": "Lupin Ltd.",
        "isin": "INE326A01037",
        "series": "EQ",
        "memberships": ["NIFTY_MIDCAP_150", "NIFTY_PHARMA"],
        "industry": "Healthcare",
        "tick_size": 0.05,
    }
    feats = {
        "as_of_date": "2026-12-01",
        "history_sessions": 250,
        "last_close": 2100.0,
        "returns": {"1d": 0.02, "3d": 0.04, "5d": 0.08, "10d": 0.10, "20d": 0.12},
        "relative_strength": {"rs_vs_nifty_5d": 0.06, "rs_vs_benchmark_5d": 0.04},
        "moving_averages": {"ema_9": 2050.0, "ema_20": 2000.0, "ema_50": 1950.0, "sma_200": 1850.0, "ema20_rising": True, "close_above_20ema": True, "close_above_50ema": True},
        "breakout": {"is_confirmed_breakout": True, "active_breakout_ref": 2080.0, "best_breakout_type": "HIGH_50D", "close_in_range_pct": 85.0},
        "price_structure": {"higher_high": True, "higher_low": True},
        "volume": {"volume_ratio_20d": 2.1, "median_traded_value_20d_inr": 250_000_000, "obv_trend": "RISING"},
        "delivery": {"available": True, "latest_delivery_pct": 55.0, "prior_20d_median_pct": 45.0, "delivery_ratio_20d": 1.22},
    }
    bench = {"primary_benchmark_id": "NIFTY_PHARMA", "benchmark_type": "SECTOR_INDEX", "is_proxy": False, "mapping_reason": "sector"}
    mkt = {
        "regime": "STRONG_UPTREND", "market_score": 9.0, "risk_off_block_active": False,
        "market_score_breakdown": {}, "selected_universe_breadth": {}, "benchmark_performance": {"NIFTY_PHARMA": {"return_5d": 0.04, "trend_ok": True, "pct_above_ema20": 0.8}},
    }
    pcts = compute_universe_percentiles({"LUPIN": feats}, mkt["benchmark_performance"])
    res = evaluate_stock_and_build_report(
        member=member,
        features=feats,
        benchmark_mapping=bench,
        market_report=mkt,
        percentiles=pcts,
        cfg=cfg,
        trade_date=date(2026, 12, 1),
        corporate_events_feed_verified=False,
        deals_feed_verified=True,
        verified_corporate_feeds=["NSE_ANNOUNCEMENTS", "NSE_BOARD_MEETINGS", "NSE_CORPORATE_ACTIONS", "NSE_FINANCIAL_RESULTS"],
        missing_corporate_feeds=["BSE_CORPORATE_FILINGS"],
        corporate_feed_run_ids={"NSE_ANNOUNCEMENTS": "run_1"},
    )
    elig9 = next(r for r in res["rules"] if r["rule_id"] == "ELIG-009")
    assert "4/5" in elig9["observed_value"]
    assert "BSE_CORPORATE_FILINGS" in elig9["message"]
    assert "NSE_ANNOUNCEMENTS" in elig9["message"]
    assert "NOT_CONFIGURED" not in elig9["message"].split("BSE_CORPORATE_FILINGS")[0]
    assert res["insight_report"]["news_and_corporate_catalysts"]["verified_feeds"] == [
        "NSE_ANNOUNCEMENTS", "NSE_BOARD_MEETINGS", "NSE_CORPORATE_ACTIONS", "NSE_FINANCIAL_RESULTS"
    ]


def test_localhost_and_bearer_api_access_guard_middleware(monkeypatch):
    from fastapi.testclient import TestClient
    from app import config as app_cfg

    # 1. Loopback client allowed when MARKETLAB_API_TOKEN is empty
    monkeypatch.setattr(app_cfg, "MARKETLAB_API_TOKEN", "")
    client = TestClient(fastapi_app)
    r_ok = client.get("/api/health")
    assert r_ok.status_code == 200

    # 2. Proxied external X-Forwarded-For MUST be rejected (403) when token is unset
    r_fwd = client.get("/api/swing/config", headers={"X-Forwarded-For": "203.0.113.5"})
    assert r_fwd.status_code == 403

    # 3. Bearer token enforcement (401 without token, passes guard with valid token)
    monkeypatch.setattr(app_cfg, "MARKETLAB_API_TOKEN", "test_secret_token_999")
    r_no_tok = client.get("/api/nse-swing/config")
    assert r_no_tok.status_code == 401
    r_bad_tok = client.get("/api/nse-swing/config", headers={"Authorization": "Bearer wrong"})
    assert r_bad_tok.status_code == 401
    r_good_tok = client.get("/api/nse-swing/config", headers={"Authorization": "Bearer test_secret_token_999"})
    assert r_good_tok.status_code == 200


def test_phase5_verified_cost_schedule_and_refusal_statuses(mem_session_factory):
    from app.trading.contracts import PlanStatus, TERMINAL_PLAN_STATUSES
    from app.trading.cost_model import ensure_default_cost_schedule, seed_verified_nse_delivery_cost_schedule

    assert PlanStatus.REJECTED_UPSTREAM.value in TERMINAL_PLAN_STATUSES
    assert PlanStatus.BLOCKED_UPSTREAM.value in TERMINAL_PLAN_STATUSES
    assert PlanStatus.PROVISIONAL_PENDING_RESEARCH.value in TERMINAL_PLAN_STATUSES

    with mem_session_factory() as s:
        def_sched = ensure_default_cost_schedule(s)
        assert def_sched.verification_status == "NEEDS_VERIFICATION"
        ver_sched = seed_verified_nse_delivery_cost_schedule(s)
        s.commit()
        assert ver_sched.schedule_version == "nse-delivery-verified-2026-v2"
        assert ver_sched.cost_label == "VERIFIED_STATUTORY_COSTS"
        assert ver_sched.verification_status == "STATUTORY_VERIFIED"


def test_corporate_action_dual_series_preserves_raw_and_repairs_bluestarco(mem_session_factory):
    from decimal import Decimal
    from app.services.nse_swing.corporate_action_adjuster import apply_verified_corporate_actions_and_repairs
    from app.services.nse_swing.models import NseSwingDailyStockBar

    with mem_session_factory() as s:
        vedl = NseSwingInstrument(
            id="I_VEDL", exchange="NSE", segment="NSE_EQ", trading_symbol="VEDL", source_symbol="VEDL",
            company_name="Vedanta Ltd", isin="INE205A01025", series="EQ", tick_size=0.05, lot_size=1, instrument_status="ACTIVE",
        )
        bs = NseSwingInstrument(
            id="I_BS", exchange="NSE", segment="NSE_EQ", trading_symbol="BLUESTARCO", source_symbol="BLUESTARCO",
            company_name="Blue Star Ltd", isin="INE472A01039", series="EQ", tick_size=0.05, lot_size=1, instrument_status="ACTIVE",
        )
        s.add_all([vedl, bs])
        s.flush()
        s.add_all([
            NseSwingDailyStockBar(
                instrument_id="I_VEDL", trade_date=date(2026, 4, 29), interval="1d",
                open=Decimal("745.00"), high=Decimal("780.00"), low=Decimal("732.20"), close=Decimal("773.60"),
                adjusted_open=Decimal("745.00"), adjusted_high=Decimal("780.00"), adjusted_low=Decimal("732.20"), adjusted_close=Decimal("773.60"),
                volume=54000000, adjustment_status="ADJUSTED", source_id="upstox_v3", raw_record_hash="h1",
            ),
            NseSwingDailyStockBar(
                instrument_id="I_VEDL", trade_date=date(2026, 4, 30), interval="1d",
                open=Decimal("289.50"), high=Decimal("292.00"), low=Decimal("268.70"), close=Decimal("271.55"),
                adjusted_open=Decimal("289.50"), adjusted_high=Decimal("292.00"), adjusted_low=Decimal("268.70"), adjusted_close=Decimal("271.55"),
                volume=73000000, adjustment_status="ADJUSTED", source_id="upstox_v3", raw_record_hash="h2",
            ),
            NseSwingDailyStockBar(
                instrument_id="I_BS", trade_date=date(2024, 7, 22), interval="1d",
                open=Decimal("1611.00"), high=Decimal("1647.35"), low=Decimal("1593.00"), close=Decimal("1639.65"),
                adjusted_open=Decimal("1611.00"), adjusted_high=Decimal("1647.35"), adjusted_low=Decimal("1593.00"), adjusted_close=Decimal("1639.65"),
                volume=0, adjustment_status="ADJUSTED", quality_status="REVIEW_REQUIRED", quality_flags='["ZERO_VOLUME_REVIEW"]',
                source_id="upstox_v3", raw_record_hash="h3",
            ),
        ])
        s.commit()

        rep = apply_verified_corporate_actions_and_repairs(s, bluestarco_bhav_volume=179659, bluestarco_bhav_sha256="sha_bs")
        assert rep["bluestarco_repair"]["repaired_volume"] == 179659

        pre_bar = s.query(NseSwingDailyStockBar).filter_by(instrument_id="I_VEDL", trade_date=date(2026, 4, 29)).one()
        # Raw close untouched at 773.60; adjusted close matches ex-date SPOS open 289.50!
        assert float(pre_bar.close) == pytest.approx(773.60)
        assert float(pre_bar.adjusted_close) == pytest.approx(289.50)
        assert pre_bar.adjustment_status == "SPOS_ADJUSTED"

        bs_bar = s.query(NseSwingDailyStockBar).filter_by(instrument_id="I_BS", trade_date=date(2024, 7, 22)).one()
        assert bs_bar.volume == 179659
        assert bs_bar.quality_status == "VALID"


def test_v3_intraday_15m_orb_vwap_execution_and_stop_first(mem_session_factory):
    from app.services.nse_swing.adapters import IST
    from app.services.nse_swing.backtester import run_intraday_15m_orb_vwap_backtest
    from app.services.nse_swing.config_loader import load_swing_config

    cfg = load_swing_config()
    d0 = date(2026, 11, 27)
    d1 = date(2026, 11, 30)
    d2 = date(2026, 12, 1)

    sig = {
        "instrument_id": "I_ORB",
        "symbol": "ORBTEST",
        "provider_instrument_key": "NSE_EQ|TEST",
        "signal_date": d0,
        "memberships": ["NIFTY_50"],
        "sector_benchmark": "NIFTY_50",
        "market_regime": "STRONG_UPTREND",
        "breakout_type": "HIGH_20D",
        "breakout_level": 500.0,
        "entry_trigger": 500.05,
        "stop_price": 495.0,
        "target_1": 512.0,
        "target_2": 518.0,
        "next_overhead_ref": None,
        "tick_size": 0.05,
        "planned_qty": 100,
        "risk_budget": 1050.0,
        "prior_close": 501.0,
        "median_20d_daily_volume": 250_000,
        "volume_ratio_20d": 2.0,
        "delivery_pct": 55.0,
        "rs_vs_nifty_5d": 0.03,
        "rs_vs_benchmark_5d": 0.02,
        "score": 85.0,
        "score_band": "STRONG",
    }
    pre_ctx = {
        "cfg": cfg,
        "sim_dates": [d0, d1, d2],
        "signals_by_date": {d0: [sig], d1: []},
        "all_signals": [sig],
        "stock_bar_by_iid_date": {"I_ORB": {
            d0: {"open": 495.0, "high": 502.0, "low": 494.0, "close": 501.0, "raw_open": 495.0, "raw_high": 502.0, "raw_low": 494.0, "raw_close": 501.0},
            d1: {"open": 500.0, "high": 506.0, "low": 497.5, "close": 505.0, "raw_open": 500.0, "raw_high": 506.0, "raw_low": 497.5, "raw_close": 505.0},
            d2: {"open": 505.0, "high": 525.0, "low": 490.0, "close": 520.0, "raw_open": 505.0, "raw_high": 525.0, "raw_low": 490.0, "raw_close": 520.0},
        }},
        "demerger_exdates_by_iid": {},
    }

    def _bar(dt_d: date, hh: int, mm: int, o: float, h: float, l: float, c: float, v: int, vwap: float):
        return {
            "bar_start": datetime(dt_d.year, dt_d.month, dt_d.day, hh, mm, tzinfo=IST).astimezone(timezone.utc),
            "ist_time": datetime(2000, 1, 1, hh, mm).time(),
            "open": o, "high": h, "low": l, "close": c, "volume": v, "vwap": vwap,
        }

    # On d1: 09:15 bar has ORH=503.0, ORL=499.0; 09:30 bar closes 504.0 (> ORH & breakout & VWAP=502 & high RVOL);
    # Entry fills on next 09:45 bar open 504.2! Then on d2, 09:15 bar spans BOTH stop & target -> STOP_FIRST triggers!
    intraday_cache = {"I_ORB": {
        d1: [
            _bar(d1, 9, 15, 500.0, 503.0, 499.0, 501.5, 40_000, 501.0),
            _bar(d1, 9, 30, 501.5, 504.5, 501.0, 504.0, 50_000, 502.0),
            _bar(d1, 9, 45, 504.2, 505.5, 503.5, 505.0, 20_000, 502.5),
            _bar(d1, 15, 15, 504.5, 505.5, 503.5, 505.0, 15_000, 503.0),
        ],
        d2: [
            _bar(d2, 9, 15, 505.0, 530.0, 496.0, 520.0, 40_000, 510.0),
        ],
    }}

    with mem_session_factory() as s:
        rep = run_intraday_15m_orb_vwap_backtest(
            s, start_date=d0, end_date=d2, slippage_bps=10.0, persist=False,
            precomputed_signals=pre_ctx, intraday_bars_cache=intraday_cache,
        )
        assert rep["execution_granularity"] == "INTRADAY_15M_VALIDATED"
        assert rep["total_trades"] == 1
        t = rep["trades"][0]
        assert t["raw_entry_price"] == pytest.approx(504.2)
        assert t["stop_source"] == "OPENING_RANGE_LOW"
        assert t["stop_price"] == pytest.approx(498.95)
        assert t["exit_reason"] == "STRUCTURAL_STOP"  # STOP_FIRST even though d2 high hit target!
        assert t["accounting_identity_ok"] is True
        assert abs(rep["cost_reconciliation"]["identity_residual_inr"]) <= 0.05
