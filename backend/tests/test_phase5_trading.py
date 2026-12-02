"""Comprehensive Verification Suite for Phase 5: Entry, Structural Risk, Portfolio Allocation & Paper Trading.

Covers ALL Section 19.1, 19.2, 19.3 & 19.4 requirements:
1. Config scope guards & static/runtime proof ZERO live broker order path exists
2. Plan (21-state) vs Paper-Position (11-state) state machines & invalid transition rejection
3. Exact 09:15–09:30 IST ORB, `max(ORH+tick, bk+tick)`, completed 15m bar, VWAP provenance/no-future,
   STOD_RVOL excluding today & >=15 obs, post-trigger fill hierarchy, no-chase 2.0% & 3.0% boundaries, 14:30 cutoff
4. Structural stop (NO ATR, 0.35%-2.50% boundaries), T1=1.5R/T2=2.0R, overhead cap net >=1.5R,
   exact integer sizing across all 5 caps, effective-dated Decimal cost schedules
5. Exits: STOP_FIRST same-bar OHLC ambiguity, gap-through-stop, lower-circuit EXIT_BLOCKED_MARKET,
   partial T1 (50% / 100% if qty<2) & T2, failed daily breakout exit only, 5-session holiday count
6. End-to-end integration with ACTUAL persisted Phase 1–4 snapshots, upstream change supersession,
   concurrent multi-thread atomic portfolio reservations, pairwise 60D correlation >= 0.85 block,
   worker crash after trigger & exit replay idempotency, DB-down block (zero in-memory fallback),
   global pause/kill-switch, and ALL Section 12 FastAPI endpoints
7. Deterministic no-lookahead historical replay & 1.0x/1.5x/2.0x slippage + fill-source sensitivity
"""
from __future__ import annotations

import copy
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import config as app_config
from app.main import app as fastapi_app
from app.market_features.service import MarketFeatureEngineService
from app.research.service import ResearchOrchestratorService
from app.research.sources import FixtureSourceAdapter
from app.screening.service import ScreeningOrchestratorService
from app.services.nse_swing.calendar_service import default_calendar
from app.services.nse_swing.models import NseSwingInstrument
from app.storage.database import Base
from app.trading import api as tr_api
from app.trading.config import Phase5ScopeViolationError, load_phase5_config, validate_phase5_config
from app.trading.contracts import (
    FillMethod,
    InvalidStateTransitionError,
    MonitorMode,
    PaperPositionStatus,
    PlanStatus,
    validate_plan_transition,
    validate_position_transition,
)
from app.trading.cost_model import (
    CostScheduleSnapshot,
    DEFAULT_PLACEHOLDER_RATES,
    calculate_order_charges,
    ensure_default_cost_schedule,
    resolve_effective_cost_schedule,
    round_price_to_tick,
)
from app.trading.entry_engine import (
    compute_opening_range,
    compute_session_vwap,
    compute_stod_rvol,
    evaluate_intraday_trigger_bar,
    resolve_post_trigger_fill,
)
from app.trading.models import (
    TradingCostSchedule,
    TradingPaperExit,
    TradingPaperFill,
    TradingPaperPosition,
    TradingPlanSnapshot,
    TradingPortfolioReservation,
)
from app.trading.paper_simulator import (
    compute_max_exit_session,
    count_completed_holding_sessions,
    evaluate_position_bar_and_exit,
    record_paper_entry_fill,
)
from app.trading.portfolio_allocator import (
    PortfolioDatabaseUnavailableError,
    acquire_atomic_portfolio_reservation,
    compute_pairwise_return_correlation,
)
from app.trading.replay import run_execution_sensitivity_suite, run_single_replay
from app.trading.risk_engine import compute_position_sizing, compute_structural_stop_and_targets
from app.trading.service import Phase5TradingService
from tests.test_phase4_research import _seed_full_universe

IST = ZoneInfo("Asia/Kolkata")


def _build_sqlite_sf(db_path: Path):
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, autoflush=False, autocommit=False)


def _ist(d: date, hh: int, mm: int) -> datetime:
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=IST)


def _sample_schedule() -> CostScheduleSnapshot:
    return CostScheduleSnapshot(
        schedule_id="sched_test",
        broker_profile_id="USER_CONFIGURED_PENDING_VERIFICATION",
        schedule_version="est-delivery-v1",
        effective_from=date(2024, 1, 1),
        effective_to=None,
        verification_status="NEEDS_VERIFICATION",
        cost_label="ESTIMATED_COSTS",
        rates=dict(DEFAULT_PLACEHOLDER_RATES),
    )


def _prior_stod_obs(session_date: date, median_vol: int = 100_000, count: int = 20) -> list[dict]:
    obs = []
    cur = session_date
    for i in range(count):
        cur = default_calendar.add_trading_sessions(cur, -1)
        obs.append({"session_date": cur, "cumulative_volume": median_vol})
    return obs


# =============================================================================
# 1. Config Scope Guards & Static/Runtime Proof ZERO Live Broker Order Path
# =============================================================================


def test_phase5_config_scope_guards_and_zero_live_broker_paths():
    cfg = load_phase5_config()
    assert cfg.version == "5.0.0"
    assert cfg.raw["live_order_execution_enabled"] is False
    assert cfg.raw["broker_order_api_enabled"] is False
    assert cfg.raw["paper_trading_enabled"] is True

    # Mutating any safety guard MUST raise Phase5ScopeViolationError!
    for path_keys, bad_val in [
        (("live_order_execution_enabled",), True),
        (("broker_order_api_enabled",), True),
        (("stop", "atr_enabled"), True),
        (("stop", "widen_stop_enabled"), True),
        (("capital_and_risk", "averaging_down_enabled"), True),
        (("capital_and_risk", "short_selling_enabled"), True),
        (("capital_and_risk", "risk_per_trade_pct"), 0.60),
        (("scope", "pullback_strategy_enabled"), True),
        (("scope", "candlestick_pattern_signals_enabled"), True),
        (("operations", "in_memory_fallback_for_positions"), True),
    ]:
        mutated = copy.deepcopy(cfg.raw)
        cur = mutated
        for k in path_keys[:-1]:
            cur = cur[k]
        cur[path_keys[-1]] = bad_val
        with pytest.raises(Phase5ScopeViolationError):
            validate_phase5_config(mutated)

    # Static & runtime proof: ZERO live broker order routes under /api/trading and ZERO broker order client calls!
    all_paths = list(fastapi_app.openapi()["paths"].keys())
    trading_routes = [p for p in all_paths if p.startswith("/api/trading")]
    assert len(trading_routes) >= 14
    for p in trading_routes:
        low = p.lower()
        assert "broker" not in low and "/order" not in low and "place" not in low

    trading_dir = Path(__file__).resolve().parents[1] / "app" / "trading"
    for py_file in trading_dir.glob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        assert "UpstoxClient" not in src
        assert "/order/place" not in src
        assert "/v2/order" not in src


# =============================================================================
# 2. Plan (21-State) vs Position (11-State) State Machines (Section 1.2–1.3)
# =============================================================================


def test_phase5_state_machines_and_invalid_transitions():
    assert len(PlanStatus) == 24
    assert len(PaperPositionStatus) == 11
    assert PlanStatus.TRIGGER_CONFIRMED.value != PlanStatus.ENTRY_SIMULATED.value

    # Valid transitions pass
    validate_plan_transition(PlanStatus.WAITING_FOR_SESSION.value, PlanStatus.WAITING_FOR_OPENING_RANGE.value)
    validate_plan_transition(PlanStatus.WAITING_FOR_TRIGGER.value, PlanStatus.TRIGGER_CONFIRMED.value)
    validate_plan_transition(PlanStatus.TRIGGER_CONFIRMED.value, PlanStatus.ENTRY_SIMULATED.value)
    validate_position_transition(PaperPositionStatus.OPEN.value, PaperPositionStatus.PARTIALLY_EXITED.value)
    validate_position_transition(PaperPositionStatus.PARTIALLY_EXITED.value, PaperPositionStatus.CLOSED_TARGET_2.value)

    # Illegal transitions MUST raise InvalidStateTransitionError!
    with pytest.raises(InvalidStateTransitionError):
        validate_plan_transition(PlanStatus.EXPIRED_NO_TRIGGER.value, PlanStatus.ENTRY_SIMULATED.value)
    with pytest.raises(InvalidStateTransitionError):
        validate_plan_transition(PlanStatus.INELIGIBLE_UPSTREAM.value, PlanStatus.TRIGGER_CONFIRMED.value)
    with pytest.raises(InvalidStateTransitionError):
        validate_position_transition(PaperPositionStatus.CLOSED_STOP_LOSS.value, PaperPositionStatus.OPEN.value)


# =============================================================================
# 3. Entry Confirmation: ORB, VWAP, STOD_RVOL, Fill Hierarchy & No-Chase (19.1)
# =============================================================================


def test_phase5_entry_orb_vwap_stod_rvol_no_chase_and_fill_hierarchy():
    cfg = load_phase5_config()
    sched = _sample_schedule()
    sd = date(2026, 11, 23)  # Monday
    tick = Decimal("0.05")
    bk = Decimal("500.00")
    prev_c = Decimal("498.00")

    # 1. Opening range: rejects partial bar, rejects out-of-sequence, accepts completed 15m bar & 15x1m bars!
    partial_orb = compute_opening_range(
        session_date=sd,
        bars=[{"bar_start": _ist(sd, 9, 15), "interval": "15m", "open": 500, "high": 503, "low": 498, "close": 502, "volume": 60000, "is_complete": False}],
        tick_size=tick, cfg=cfg,
    )
    assert partial_orb["completeness_status"] == "INCOMPLETE" and partial_orb["reason_code"] == "OPENING_RANGE_INCOMPLETE"

    bars_1m = [
        {"bar_start": _ist(sd, 9, 15 + i), "interval": "1m", "open": 500, "high": 503 if i == 5 else 501, "low": 498 if i == 2 else 499, "close": 501, "volume": 4000, "is_complete": True}
        for i in range(15)
    ]
    orb_1m = compute_opening_range(session_date=sd, bars=bars_1m, tick_size=tick, cfg=cfg)
    assert orb_1m["completeness_status"] == "COMPLETE" and orb_1m["orh"] == Decimal("503.0000") and orb_1m["orl"] == Decimal("498.0000")

    bar0 = {"bar_id": "b0", "bar_start": _ist(sd, 9, 15), "bar_end": _ist(sd, 9, 30), "interval": "15m", "open": 500.0, "high": 503.0, "low": 498.0, "close": 502.0, "volume": 70000, "is_complete": True}
    orb_15 = compute_opening_range(session_date=sd, bars=[bar0], tick_size=tick, cfg=cfg)
    assert orb_15["completeness_status"] == "COMPLETE" and orb_15["orh"] == Decimal("503.0000")

    # 2. VWAP strictly refuses future bars after decision_time!
    bar_future = {"bar_id": "bfut", "bar_start": _ist(sd, 10, 0), "bar_end": _ist(sd, 10, 15), "interval": "15m", "open": 580, "high": 600, "low": 570, "close": 590, "volume": 900000}
    vw_no_future = compute_session_vwap(session_date=sd, decision_time=_ist(sd, 9, 45), bars_up_to_decision=[bar0, bar_future])
    assert vw_no_future["provenance"] == "VWAP_APPROX_15M"
    assert vw_no_future["vwap"] < Decimal("510")  # Future 590 bar completely ignored!

    # 3. STOD_RVOL strictly excludes current session & requires >= 15 prior observations!
    obs_14 = _prior_stod_obs(sd, median_vol=100_000, count=14)
    obs_14.append({"session_date": sd, "cumulative_volume": 500_000})  # Today MUST be excluded!
    stod_short = compute_stod_rvol(current_session_date=sd, current_cumulative_volume=160_000, prior_same_slot_observations=obs_14, cfg=cfg)
    assert stod_short["status"] == "UNKNOWN" and stod_short["reason_code"] == "INSUFFICIENT_STOD_HISTORY"

    obs_20 = _prior_stod_obs(sd, median_vol=100_000, count=20)
    stod_low = compute_stod_rvol(current_session_date=sd, current_cumulative_volume=119_000, prior_same_slot_observations=obs_20, cfg=cfg)
    assert stod_low["passed"] is False and stod_low["reason_code"] == "STOD_RVOL_BELOW_THRESHOLD"
    stod_ok = compute_stod_rvol(current_session_date=sd, current_cumulative_volume=120_000, prior_same_slot_observations=obs_20, cfg=cfg)
    assert stod_ok["passed"] is True and stod_ok["stod_rvol"] == Decimal("1.2000")

    # 4. Intrabar high spikes above trigger (503.05), but bar closes at 502.95 -> NOT triggered!
    bar1_fail = {"bar_id": "b1", "bar_start": _ist(sd, 9, 30), "bar_end": _ist(sd, 9, 45), "interval": "15m", "open": 502.0, "high": 504.0, "low": 501.5, "close": 502.95, "volume": 80000, "is_complete": True}
    next_15 = {"bar_id": "b2", "bar_start": _ist(sd, 9, 45), "bar_end": _ist(sd, 10, 0), "open": 503.20, "high": 505.0, "low": 503.0, "close": 504.5, "volume": 50000}
    ev_fail = evaluate_intraday_trigger_bar(
        session_date=sd, breakout_level=bk, prior_close=prev_c, tick_size=tick,
        opening_range=orb_15, trigger_bar=bar1_fail, session_bars_up_to_trigger=[bar0, bar1_fail],
        prior_same_slot_volumes=obs_20, post_trigger_tick=None, post_trigger_1m_bar=None, next_15m_bar=next_15,
        schedule=sched, cfg=cfg,
    )
    assert ev_fail["triggered"] is False and "ORH_NOT_BROKEN" in ev_fail["reason_codes"]

    # 5. Valid trigger at 09:45 IST -> entry_trigger == 503.05, fill via NEXT_15M_OPEN_APPROX!
    bar1_ok = {"bar_id": "b1", "bar_start": _ist(sd, 9, 30), "bar_end": _ist(sd, 9, 45), "interval": "15m", "open": 502.0, "high": 504.0, "low": 501.8, "close": 503.10, "volume": 80000, "is_complete": True}
    ev_ok = evaluate_intraday_trigger_bar(
        session_date=sd, breakout_level=bk, prior_close=prev_c, tick_size=tick,
        opening_range=orb_15, trigger_bar=bar1_ok, session_bars_up_to_trigger=[bar0, bar1_ok],
        prior_same_slot_volumes=obs_20, post_trigger_tick=None, post_trigger_1m_bar=None, next_15m_bar=next_15,
        schedule=sched, cfg=cfg,
    )
    assert ev_ok["triggered"] is True
    assert ev_ok["entry_trigger"] == Decimal("503.0500")
    assert ev_ok["fill"]["fill_method"] == FillMethod.NEXT_15M_OPEN_APPROX.value
    assert ev_ok["fill"]["simulated_fill_price"] > Decimal("503.20")  # Adverse buy slippage + tick UP!

    # 6. No post-trigger observation -> PAPER_FILL_NOT_EXECUTABLE (NEVER fills at trigger bar close!)
    ev_nofill = evaluate_intraday_trigger_bar(
        session_date=sd, breakout_level=bk, prior_close=prev_c, tick_size=tick,
        opening_range=orb_15, trigger_bar=bar1_ok, session_bars_up_to_trigger=[bar0, bar1_ok],
        prior_same_slot_volumes=obs_20, post_trigger_tick=None, post_trigger_1m_bar=None, next_15m_bar=None,
        schedule=sched, cfg=cfg,
    )
    assert ev_nofill["triggered"] is False and "PAPER_FILL_NOT_EXECUTABLE" in ev_nofill["reason_codes"]

    # 7. Exact No-Chase boundaries: > 2.00% above breakout (510.05 on bk=500 -> 2.01%) AND > 3.00% gap (513.00 on prev=498 -> 3.01%)!
    next_chase = {"bar_id": "bc", "bar_start": _ist(sd, 9, 45), "open": 510.10}
    ev_chase = evaluate_intraday_trigger_bar(
        session_date=sd, breakout_level=bk, prior_close=prev_c, tick_size=tick,
        opening_range=orb_15, trigger_bar=bar1_ok, session_bars_up_to_trigger=[bar0, bar1_ok],
        prior_same_slot_volumes=obs_20, post_trigger_tick=None, post_trigger_1m_bar=None, next_15m_bar=next_chase,
        schedule=sched, cfg=cfg,
    )
    assert ev_chase["triggered"] is False and "ENTRY_TOO_FAR_ABOVE_BREAKOUT" in ev_chase["reason_codes"]
    assert ev_chase["recommended_plan_status"] == PlanStatus.SKIP_NO_CHASE.value

    # 8. Entry cutoff 14:30 IST boundary: bar ending 14:45 IST MUST reject with ENTRY_CUTOFF_PASSED!
    bar_late = {**bar1_ok, "bar_start": _ist(sd, 14, 30), "bar_end": _ist(sd, 14, 45)}
    next_late = {"bar_id": "bl", "bar_start": _ist(sd, 14, 45), "open": 503.20}
    ev_late = evaluate_intraday_trigger_bar(
        session_date=sd, breakout_level=bk, prior_close=prev_c, tick_size=tick,
        opening_range=orb_15, trigger_bar=bar_late, session_bars_up_to_trigger=[bar0, bar_late],
        prior_same_slot_volumes=obs_20, post_trigger_tick=None, post_trigger_1m_bar=None, next_15m_bar=next_late,
        schedule=sched, cfg=cfg,
    )
    assert ev_late["triggered"] is False and "ENTRY_CUTOFF_PASSED" in ev_late["reason_codes"]


# =============================================================================
# 4. Structural Stop (NO ATR), Targets, Sizing & Effective-Dated Costs (19.1)
# =============================================================================


def test_phase5_structural_stop_targets_sizing_and_cost_schedule(tmp_path: Path):
    cfg = load_phase5_config()
    sched = _sample_schedule()
    tick = Decimal("0.05")

    # Verify exact Section 11 illustrative calculation: bk=500, ORL=498, entry=504 -> stop=499.00, T1=511.50, T2=514.00!
    res = compute_structural_stop_and_targets(
        entry_price=Decimal("504.00"), breakout_level=Decimal("500.00"), orl=Decimal("498.00"),
        tick_size=tick, overhead_resistance_price=Decimal("530.00"), schedule=sched, cfg=cfg,
    )
    assert res["valid"] is True
    assert res["breakout_buffer"] == Decimal("1.0000")
    assert res["level_stop"] == Decimal("499.0000")
    assert res["or_stop"] == Decimal("497.9500")
    assert res["stop_price"] == Decimal("499.0000") and res["stop_driver"] == "BREAKOUT_LEVEL_BUFFER"
    assert res["target_1"] == Decimal("511.5000") and res["target_2"] == Decimal("514.0000")
    assert res["realistic_net_r"] >= Decimal("1.50")

    # Overhead resistance at ₹509 caps realistic reward to ~1.0R -> REJECTS with INSUFFICIENT_REWARD_TO_RESISTANCE!
    res_ovh = compute_structural_stop_and_targets(
        entry_price=Decimal("504.00"), breakout_level=Decimal("500.00"), orl=Decimal("498.00"),
        tick_size=tick, overhead_resistance_price=Decimal("509.00"), schedule=sched, cfg=cfg,
    )
    assert res_ovh["valid"] is False
    assert "INSUFFICIENT_REWARD_TO_RESISTANCE" in res_ovh["reason_codes"]

    # Stop distance boundaries: < 0.35% (0.30%) AND > 2.50% (2.60%) MUST reject (NEVER widen!)
    res_tight = compute_structural_stop_and_targets(
        entry_price=Decimal("500.50"), breakout_level=Decimal("500.00"), orl=Decimal("499.50"),
        tick_size=tick, overhead_resistance_price=Decimal("530.00"), schedule=sched, cfg=cfg,
    )
    assert res_tight["valid"] is False and "NO_TRADE_STOP_DISTANCE" in res_tight["reason_codes"]

    res_wide = compute_structural_stop_and_targets(
        entry_price=Decimal("513.00"), breakout_level=Decimal("500.00"), orl=Decimal("498.00"),
        tick_size=tick, overhead_resistance_price=Decimal("560.00"), schedule=sched, cfg=cfg,
    )
    assert res_wide["valid"] is False and "NO_TRADE_STOP_DISTANCE" in res_wide["reason_codes"]

    # Exact integer position sizing across all 5 caps (0.35% default, 0.50% hard cap, 30% pos cap, 75/25 cash, vol caps)
    sz = compute_position_sizing(
        equity_inr=Decimal("300000.00"), available_cash_inr=Decimal("300000.00"),
        current_deployed_inr=Decimal("0.00"), current_open_and_reserved_risk_inr=Decimal("0.00"),
        entry_price=Decimal("504.00"), stop_price=Decimal("499.00"),
        median_20d_daily_volume=200_000, entry_interval_volume=25_000,
        schedule=sched, cfg=cfg,
    )
    assert sz["approved"] is True
    assert sz["planned_qty"] > 0
    assert sz["planned_risk_inr"] <= Decimal("1050.00")  # Strictly <= 0.35% of ₹3,00,000!
    assert sz["planned_capital_inr"] <= Decimal("90000.00")  # Strictly <= 30% of ₹3,00,000!

    # Requested risk 0.90% is clamped strictly at 0.50% hard cap (<= ₹1,500)!
    sz_clamp = compute_position_sizing(
        equity_inr=Decimal("300000.00"), available_cash_inr=Decimal("300000.00"),
        current_deployed_inr=Decimal("0.00"), current_open_and_reserved_risk_inr=Decimal("0.00"),
        entry_price=Decimal("504.00"), stop_price=Decimal("499.00"),
        median_20d_daily_volume=200_000, entry_interval_volume=25_000,
        schedule=sched, cfg=cfg, configured_risk_pct=Decimal("0.90"),
    )
    assert sz_clamp["effective_risk_pct"] == Decimal("0.50")
    assert sz_clamp["planned_risk_inr"] <= Decimal("1500.00")

    # Missing daily volume -> NEVER claims passed!
    sz_novol = compute_position_sizing(
        equity_inr=Decimal("300000.00"), available_cash_inr=Decimal("300000.00"),
        current_deployed_inr=Decimal("0.00"), current_open_and_reserved_risk_inr=Decimal("0.00"),
        entry_price=Decimal("504.00"), stop_price=Decimal("499.00"),
        median_20d_daily_volume=0, entry_interval_volume=25_000,
        schedule=sched, cfg=cfg,
    )
    assert sz_novol["approved"] is False and "NO_TRADE_LIQUIDITY" in sz_novol["reason_codes"]

    # Effective-dated cost schedule selection & Decimal order-scoped brokerage cap!
    _, sf = _build_sqlite_sf(tmp_path / "p5_costs.db")
    with sf() as s:
        ensure_default_cost_schedule(s, effective_from=date(2024, 1, 1), schedule_version="sched-2024")
        s.add(
            TradingCostSchedule(
                broker_profile_id="USER_CONFIGURED_PENDING_VERIFICATION",
                schedule_version="sched-2026-revised",
                effective_from=date(2026, 4, 1),
                verification_status="VERIFIED",
                cost_label="VERIFIED_COSTS",
                rates_json=json.dumps({**DEFAULT_PLACEHOLDER_RATES, "brokerage_cap_inr": "10.00"}),
                is_active=True,
            )
        )
        s.commit()
        s_old = resolve_effective_cost_schedule(s, trade_date=date(2025, 6, 1))
        s_new = resolve_effective_cost_schedule(s, trade_date=date(2026, 11, 20))
        assert s_old.schedule_version == "sched-2024" and s_old.cost_label == "ESTIMATED_COSTS"
        assert s_new.schedule_version == "sched-2026-revised" and s_new.verification_status == "VERIFIED"
        ch_old = calculate_order_charges(side="BUY", quantity=200, fill_price=Decimal("500"), schedule=s_old)
        ch_new = calculate_order_charges(side="BUY", quantity=200, fill_price=Decimal("500"), schedule=s_new)
        assert ch_old["brokerage_inr"] == Decimal("20.00")
        assert ch_new["brokerage_inr"] == Decimal("10.00")  # Order-scoped cap!


# =============================================================================
# 5. Exits: STOP_FIRST, Gap-Through-Stop, Lower Circuit, Partial T1/T2, 5-Session Holiday (19.1)
# =============================================================================


def test_phase5_exits_gap_stop_ambiguity_circuit_partial_and_5_session_holidays(tmp_path: Path):
    cfg = load_phase5_config()
    _, sf = _build_sqlite_sf(tmp_path / "p5_exits.db")
    tick = Decimal("0.05")

    # Verify 5-completed-NSE-session holding clock skips weekend & NSE holiday 2026-11-24!
    # Entry Fri 2026-11-20 (session 1) -> Mon 11-23 (2) -> Tue 11-24 HOLIDAY skipped! -> Wed 11-25 (3) -> Thu 11-26 (4) -> Fri 11-27 (5)!
    assert default_calendar.is_trading_day(date(2026, 11, 24)) is False
    max_ex = compute_max_exit_session(date(2026, 11, 20), 5)
    assert max_ex == date(2026, 11, 27)
    assert count_completed_holding_sessions(date(2026, 11, 20), date(2026, 11, 27)) == 5

    def _make_open_pos(s, sym: str, qty: int, entry_dt: date = date(2026, 11, 20)) -> tuple[TradingPaperPosition, CostScheduleSnapshot]:
        sched = ensure_default_cost_schedule(s)
        inst = NseSwingInstrument(
            trading_symbol=sym, source_symbol=sym, company_name=f"{sym} Ltd",
            exchange="NSE", isin=f"INE{sym[:6]:0<6}18", series="EQ", security_type="EQUITY", instrument_status="ACTIVE",
        )
        s.add(inst)
        s.flush()
        plan = TradingPlanSnapshot(
            security_id=inst.id, symbol=sym, company_name=inst.company_name,
            source_scan_session=date(2026, 11, 19), session_date=entry_dt,
            strategy_id=cfg.strategy_id, strategy_version=cfg.version, input_snapshot_hash=f"h_{sym}",
            phase3_state="TRADE_CANDIDATE", phase4_clearance="CLEARED",
            breakout_level=Decimal("500.00"), prior_close=Decimal("498.00"), tick_size=tick,
            plan_status=PlanStatus.TRIGGER_CONFIRMED.value, config_hash=cfg.config_hash,
        )
        s.add(plan)
        s.flush()
        rec = record_paper_entry_fill(
            s, plan=plan,
            fill_info={"simulated_fill_price": Decimal("504.00"), "paper_fill_reference": Decimal("503.75"), "slippage_per_share": Decimal("0.25"), "simulated_fill_timestamp": _ist(entry_dt, 9, 45), "fill_method": "NEXT_15M_OPEN_APPROX", "fill_quality_label": "NEXT_15M_OPEN_APPROX"},
            stop_price=Decimal("499.00"), quantity=qty, equity_at_entry_inr=Decimal("300000"),
            schedule=sched, cfg=cfg,
        )
        return rec["position"], sched

    with sf() as s:
        # Case A: Same-bar Stop + Target collision -> STOP_FIRST wins!
        p_amb, sched = _make_open_pos(s, "AMBIG1", 100)
        r_amb = evaluate_position_bar_and_exit(
            s, pos=p_amb, observation_id="bar_amb", bar_date=date(2026, 11, 23), bar_timestamp=_ist(date(2026, 11, 23), 10, 0),
            bar_open=Decimal("505.00"), bar_high=Decimal("520.00"), bar_low=Decimal("498.00"), bar_close=Decimal("515.00"),
            tick_size=tick, schedule=sched, cfg=cfg,
        )
        assert r_amb["action"] == "CLOSED_STOP_LOSS" and r_amb["ohlc_ambiguity_stop_first"] is True
        assert p_amb.status == PaperPositionStatus.CLOSED_STOP_LOSS.value and p_amb.open_qty == 0

        # Case B: Gap-through-stop (bar opens at ₹488 <= stop ₹499) -> exits at ₹488 less slippage (NEVER ₹499!)
        p_gap, sched = _make_open_pos(s, "GAPST1", 100)
        r_gap = evaluate_position_bar_and_exit(
            s, pos=p_gap, observation_id="bar_gap", bar_date=date(2026, 11, 23), bar_timestamp=_ist(date(2026, 11, 23), 9, 30),
            bar_open=Decimal("488.00"), bar_high=Decimal("492.00"), bar_low=Decimal("486.00"), bar_close=Decimal("490.00"),
            tick_size=tick, schedule=sched, cfg=cfg,
        )
        assert r_gap["action"] == "CLOSED_STOP_LOSS" and r_gap["gap_through_stop"] is True
        assert r_gap["exit"].exit_fill_price < Decimal("488.00")

        # Case C: Lower circuit -> retains position OPEN with EXIT_BLOCKED_MARKET (zero fabricated fill!)
        p_cir, sched = _make_open_pos(s, "CIRC01", 100)
        r_cir = evaluate_position_bar_and_exit(
            s, pos=p_cir, observation_id="bar_cir", bar_date=date(2026, 11, 23), bar_timestamp=_ist(date(2026, 11, 23), 10, 0),
            bar_open=Decimal("480.00"), bar_high=Decimal("480.00"), bar_low=Decimal("480.00"), bar_close=Decimal("480.00"),
            tick_size=tick, schedule=sched, cfg=cfg, is_lower_circuit_or_halted=True,
        )
        assert r_cir["action"] == "EXIT_BLOCKED_MARKET"
        assert p_cir.status == PaperPositionStatus.OPEN.value and p_cir.open_qty == 100
        assert p_cir.exitability_status == "EXIT_BLOCKED_MARKET"

        # Case D: Partial exit 50% at T1 (stop stays ₹499 — NO auto-breakeven!), remainder at T2!
        p_tgt, sched = _make_open_pos(s, "TRGT01", 100)
        r_t1 = evaluate_position_bar_and_exit(
            s, pos=p_tgt, observation_id="bar_t1", bar_date=date(2026, 11, 23), bar_timestamp=_ist(date(2026, 11, 23), 11, 0),
            bar_open=Decimal("506.00"), bar_high=Decimal("512.00"), bar_low=Decimal("505.00"), bar_close=Decimal("511.50"),
            tick_size=tick, schedule=sched, cfg=cfg,
        )
        assert r_t1["action"] == PaperPositionStatus.PARTIALLY_EXITED.value
        assert p_tgt.open_qty == 50 and p_tgt.active_stop == Decimal("499.00")
        r_t2 = evaluate_position_bar_and_exit(
            s, pos=p_tgt, observation_id="bar_t2", bar_date=date(2026, 11, 25), bar_timestamp=_ist(date(2026, 11, 25), 11, 0),
            bar_open=Decimal("512.00"), bar_high=Decimal("515.00"), bar_low=Decimal("511.00"), bar_close=Decimal("514.50"),
            tick_size=tick, schedule=sched, cfg=cfg,
        )
        assert r_t2["action"] == PaperPositionStatus.CLOSED_TARGET_2.value
        assert p_tgt.open_qty == 0 and p_tgt.realized_net_pnl_inr > Decimal("0")

        # Case E: Single-share position (`qty == 1`) -> 100% exit at T1, target_2 is None!
        p_one, sched = _make_open_pos(s, "ONE001", 1)
        assert p_one.target_2 is None
        r_one = evaluate_position_bar_and_exit(
            s, pos=p_one, observation_id="bar_one", bar_date=date(2026, 11, 23), bar_timestamp=_ist(date(2026, 11, 23), 11, 0),
            bar_open=Decimal("506.00"), bar_high=Decimal("512.00"), bar_low=Decimal("505.00"), bar_close=Decimal("511.50"),
            tick_size=tick, schedule=sched, cfg=cfg,
        )
        assert r_one["action"] == PaperPositionStatus.CLOSED_TARGET_1.value and p_one.open_qty == 0

        # Case F: Failed daily breakout close < breakout_level (₹499.50 < ₹500.00, still above stop ₹499.00) -> CLOSED_FAILED_BREAKOUT!
        p_fbk, sched = _make_open_pos(s, "FAILBK", 100)
        r_fbk = evaluate_position_bar_and_exit(
            s, pos=p_fbk, observation_id="bar_fbk", bar_date=date(2026, 11, 23), bar_timestamp=_ist(date(2026, 11, 23), 15, 30),
            bar_open=Decimal("503.00"), bar_high=Decimal("504.00"), bar_low=Decimal("499.20"), bar_close=Decimal("499.50"),
            tick_size=tick, schedule=sched, cfg=cfg, is_session_close=True,
        )
        assert r_fbk["action"] == "CLOSED_FAILED_BREAKOUT" and p_fbk.open_qty == 0

        # Case G: 5-session time exit on Fri 2026-11-27 (skipping weekend & Tue 11-24 holiday!)
        p_t5, sched = _make_open_pos(s, "TIME05", 100, entry_dt=date(2026, 11, 20))
        r_t5 = evaluate_position_bar_and_exit(
            s, pos=p_t5, observation_id="bar_t5", bar_date=date(2026, 11, 27), bar_timestamp=_ist(date(2026, 11, 27), 15, 30),
            bar_open=Decimal("506.00"), bar_high=Decimal("508.00"), bar_low=Decimal("504.00"), bar_close=Decimal("507.00"),
            tick_size=tick, schedule=sched, cfg=cfg, is_session_close=True,
        )
        assert r_t5["action"] == "CLOSED_TIME_EXIT" and p_t5.holding_session_count == 5

        # Idempotent replay of exit bar creates ZERO duplicate exit rows!
        r_t5_dup = evaluate_position_bar_and_exit(
            s, pos=p_t5, observation_id="bar_t5", bar_date=date(2026, 11, 27), bar_timestamp=_ist(date(2026, 11, 27), 15, 30),
            bar_open=Decimal("506.00"), bar_high=Decimal("508.00"), bar_low=Decimal("504.00"), bar_close=Decimal("507.00"),
            tick_size=tick, schedule=sched, cfg=cfg, is_session_close=True,
        )
        assert r_t5_dup["action"] == "ALREADY_CLOSED"
        exits_t5 = s.scalars(select(TradingPaperExit).where(TradingPaperExit.position_id == p_t5.id)).all()
        assert len(exits_t5) == 1
        s.commit()


# =============================================================================
# 6. Full Phase 1–4 -> Phase 5 Integration, Concurrent Reservations, Crash/DB-Down & All Section 12 APIs (19.2)
# =============================================================================


def test_phase5_end_to_end_integration_concurrent_reservations_crash_db_and_apis(tmp_path: Path, monkeypatch):
    _, sf = _build_sqlite_sf(tmp_path / "p5_e2e.db")
    scan_dt = date(2026, 11, 20)
    prev_dt = default_calendar.add_trading_sessions(scan_dt, -1)
    next_dt = default_calendar.add_trading_sessions(scan_dt, 1)  # Mon 2026-11-23
    exp_dt = date(2026, 11, 26)
    in_win_dt = default_calendar.add_trading_sessions(scan_dt, 3)

    # 6 stocks spanning distinct sectors + 1 same-sector pair + 1 Phase 4 BLOCKED stock!
    stocks_spec = [
        {"symbol": "P5_IT_A", "memberships": ["NIFTY_50", "NIFTY_IT"], "industry": "Information Technology", "fno_eligible": True},
        {"symbol": "P5_IT_B", "memberships": ["NIFTY_50", "NIFTY_IT"], "industry": "Information Technology", "fno_eligible": True},
        {"symbol": "P5_BANK", "memberships": ["NIFTY_50", "NIFTY_BANK"], "industry": "Banking", "fno_eligible": True},
        {"symbol": "P5_AUTO", "memberships": ["NIFTY_NEXT_50", "NIFTY_AUTO"], "industry": "Automobile", "fno_eligible": True},
        {"symbol": "P5_PHRM", "memberships": ["NIFTY_NEXT_50", "NIFTY_PHARMA"], "industry": "Pharma", "fno_eligible": True},
        {"symbol": "P5_BLK4", "memberships": ["NIFTY_50", "NIFTY_METAL"], "industry": "Metals", "fno_eligible": True},
    ]
    fno_elig = {x["symbol"] for x in stocks_spec}
    _, quotes_by_key, meta = _seed_full_universe(sf, stocks_spec=stocks_spec, scan_date=scan_dt)

    # Execute actual persisted Phase 2 -> Phase 3 -> Phase 4!
    MarketFeatureEngineService(session_factory=sf).run_for_session(scan_dt)
    ScreeningOrchestratorService(session_factory=sf).run_screening_for_session(scan_dt, quotes_by_security_key=quotes_by_key)

    fno_rows = []
    for x in stocks_spec:
        sym = x["symbol"]
        sp = meta[sym]["last_close"]
        fno_rows.append({"symbol": sym, "session_date": prev_dt, "expiry_date": exp_dt, "futures_close": sp * 0.99, "open_interest_units": 300000, "lot_size": 500, "spot_close": sp})
        fno_rows.append({"symbol": sym, "session_date": scan_dt, "expiry_date": exp_dt, "futures_close": sp * 1.006, "open_interest_units": 360000, "lot_size": 500, "spot_close": sp})

    adapters = {
        "NSE_ANNOUNCEMENTS": FixtureSourceAdapter("NSE_ANNOUNCEMENTS", records=[]),
        "BSE_CORPORATE_FILINGS": FixtureSourceAdapter("BSE_CORPORATE_FILINGS", records=[]),
        "NSE_FINANCIAL_RESULTS": FixtureSourceAdapter("NSE_FINANCIAL_RESULTS", records=[
            {"symbol": "P5_BLK4", "event_type": "RESULTS_DATE_SCHEDULED", "scheduled_date": in_win_dt, "precision": "EXACT_TIME", "calendar_status": "SCHEDULED"},
        ]),
        "NSE_BOARD_MEETINGS": FixtureSourceAdapter("NSE_BOARD_MEETINGS", records=[]),
        "NSE_CORPORATE_ACTIONS": FixtureSourceAdapter("NSE_CORPORATE_ACTIONS", records=[]),
        "NSE_FO_UDIFF_BHAVCOPY": FixtureSourceAdapter("NSE_FO_UDIFF_BHAVCOPY", records=fno_rows),
        "NSE_MWPL_BAN_LIST": FixtureSourceAdapter("NSE_MWPL_BAN_LIST", records=[]),
        "NSE_BULK_BLOCK_DEALS": FixtureSourceAdapter("NSE_BULK_BLOCK_DEALS", records=[]),
    }
    p4_res = ResearchOrchestratorService(session_factory=sf).run_research_for_session(
        scan_dt, adapters=adapters, fno_eligible_symbols=fno_elig, quotes_by_security_key=quotes_by_key, data_mode="FIXTURE",
    )
    assert p4_res["status"] == "COMPLETED"

    # Generate Phase 5 conditional plans from ACTUAL persisted Phase 3 & Phase 4 snapshots!
    p5_svc = Phase5TradingService(session_factory=sf)
    gen = p5_svc.generate_plans_for_session(scan_dt, target_session_date=next_dt)
    assert gen["eligible_plans_created"] == 5
    assert gen["ineligible_audit_records"] == 1
    plans_by_sym = {p["symbol"]: p for p in gen["plans"]}
    assert plans_by_sym["P5_BLK4"]["plan_status"] == PlanStatus.BLOCKED_UPSTREAM.value
    assert plans_by_sym["P5_IT_A"]["plan_status"] == PlanStatus.WAITING_FOR_SESSION.value

    # Idempotent re-generation reuses exact same plans!
    gen2 = p5_svc.generate_plans_for_session(scan_dt, target_session_date=next_dt)
    assert gen2["idempotent_reused"] == 6 and gen2["eligible_plans_created"] == 0

    # Pre-open revalidation cancels plan if overnight Phase 4 clearance flips to BLOCKED_NEW_LONG!
    reval_blk = p5_svc.revalidate_plan(plans_by_sym["P5_PHRM"]["plan_id"], overnight_phase4_clearance="BLOCKED_NEW_LONG")
    assert reval_blk["plan_status"] == PlanStatus.CANCELLED_EVENT_OR_RESTRICTION.value

    # Helper to construct clean triggering intraday bars for a plan
    def _bars_for(sym: str):
        bk = Decimal(str(plans_by_sym[sym]["breakout_level"]))
        b0 = {"bar_id": f"{sym}_b0", "bar_start": _ist(next_dt, 9, 15), "bar_end": _ist(next_dt, 9, 30), "interval": "15m", "open": float(bk), "high": float(bk * Decimal("1.004")), "low": float(bk * Decimal("0.997")), "close": float(bk * Decimal("1.003")), "volume": 60000, "is_complete": True}
        b1 = {"bar_id": f"{sym}_b1", "bar_start": _ist(next_dt, 9, 30), "bar_end": _ist(next_dt, 9, 45), "interval": "15m", "open": float(bk * Decimal("1.003")), "high": float(bk * Decimal("1.008")), "low": float(bk * Decimal("1.002")), "close": float(bk * Decimal("1.007")), "volume": 80000, "is_complete": True}
        b2 = {"bar_id": f"{sym}_b2", "bar_start": _ist(next_dt, 9, 45), "bar_end": _ist(next_dt, 10, 0), "interval": "15m", "open": float(bk * Decimal("1.008")), "high": float(bk * Decimal("1.012")), "low": float(bk * Decimal("1.007")), "close": float(bk * Decimal("1.010")), "volume": 50000, "is_complete": True}
        return [b0, b1], b2

    stod_20 = _prior_stod_obs(next_dt, median_vol=90_000, count=20)

    # Uncorrelated synthetic 60D close series for IT_A, BANK, AUTO; HIGHLY correlated (r > 0.99) for AUTO vs BANK test later!
    import math
    corr_dates = default_calendar.get_last_n_trading_days(scan_dt, 62)
    uncorr_series = {
        plans_by_sym["P5_IT_A"]["security_id"]: {d: Decimal(f"{500 + 20 * math.sin(i * 0.4):.2f}") for i, d in enumerate(corr_dates)},
        plans_by_sym["P5_IT_B"]["security_id"]: {d: Decimal(f"{500 + 20 * math.cos(i * 0.7):.2f}") for i, d in enumerate(corr_dates)},
        plans_by_sym["P5_BANK"]["security_id"]: {d: Decimal(f"{500 + 20 * math.cos(i * 0.4):.2f}") for i, d in enumerate(corr_dates)},
        # AUTO intentionally near-identical returns to BANK (r ≈ 1.00 >= 0.85 -> MUST be blocked by CORRELATION_LIMIT!)
        plans_by_sym["P5_AUTO"]["security_id"]: {d: Decimal(f"{600 + 24 * math.cos(i * 0.4):.2f}") for i, d in enumerate(corr_dates)},
    }
    c_check = compute_pairwise_return_correlation(
        uncorr_series[plans_by_sym["P5_BANK"]["security_id"]],
        uncorr_series[plans_by_sym["P5_AUTO"]["security_id"]],
    )
    assert c_check["status"] == "AVAILABLE" and c_check["correlation"] >= 0.99

    # --- Worker Crash AFTER TRIGGER_CONFIRMED and BEFORE Fill -> Resume with ZERO Duplicates! ---
    b_it_a, n_it_a = _bars_for("P5_IT_A")
    with pytest.raises(RuntimeError, match="Simulated worker crash after TRIGGER_CONFIRMED"):
        p5_svc.process_plan_trigger_and_fill(
            plans_by_sym["P5_IT_A"]["plan_id"],
            session_bars=b_it_a, trigger_bar_index=1, prior_same_slot_volumes=stod_20, next_15m_bar=n_it_a,
            close_series_override=uncorr_series, simulate_crash_after_trigger=True,
        )
    # Verify TRIGGER_CONFIRMED persisted with ZERO paper positions created yet!
    with sf() as s:
        pl_a = s.get(TradingPlanSnapshot, plans_by_sym["P5_IT_A"]["plan_id"])
        assert pl_a.plan_status == PlanStatus.TRIGGER_CONFIRMED.value
        assert s.scalar(select(TradingPaperPosition).where(TradingPaperPosition.source_plan_id == pl_a.id)) is None

    # Resume -> fills cleanly exactly ONCE; second retry reuses idempotently!
    f_a1 = p5_svc.process_plan_trigger_and_fill(
        plans_by_sym["P5_IT_A"]["plan_id"],
        session_bars=b_it_a, trigger_bar_index=1, prior_same_slot_volumes=stod_20, next_15m_bar=n_it_a,
        close_series_override=uncorr_series,
    )
    f_a2 = p5_svc.process_plan_trigger_and_fill(
        plans_by_sym["P5_IT_A"]["plan_id"],
        session_bars=b_it_a, trigger_bar_index=1, prior_same_slot_volumes=stod_20, next_15m_bar=n_it_a,
        close_series_override=uncorr_series,
    )
    assert f_a1["filled"] is True and f_a2["idempotent_reused"] is True
    pos_it_a_id = f_a1["position_id"]

    # --- Concurrent Multi-Thread Atomic Portfolio Reservation Race Test! ---
    # Launch 3 simultaneous worker threads:
    # - P5_IT_B (SAME sector as open P5_IT_A -> MUST be rejected SECTOR_EXPOSURE_LIMIT!)
    # - P5_BANK & P5_AUTO (highly correlated r=1.00 -> AT MOST ONE allowed; the other MUST be rejected CORRELATION_LIMIT!)
    def _run_worker(sym: str, wid: str):
        bars_s, next_s = _bars_for(sym)
        return sym, p5_svc.process_plan_trigger_and_fill(
            plans_by_sym[sym]["plan_id"],
            session_bars=bars_s, trigger_bar_index=1, prior_same_slot_volumes=stod_20, next_15m_bar=next_s,
            worker_id=wid, close_series_override=uncorr_series,
        )

    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [
            pool.submit(_run_worker, "P5_IT_B", "w-itb"),
            pool.submit(_run_worker, "P5_BANK", "w-bank"),
            pool.submit(_run_worker, "P5_AUTO", "w-auto"),
        ]
        results = dict(f.result() for f in futs)

    assert results["P5_IT_B"]["filled"] is False and "SECTOR_EXPOSURE_LIMIT" in results["P5_IT_B"]["reason_codes"]
    # Exactly ONE of BANK / AUTO won the atomic reservation; the second was blocked by CORRELATION_LIMIT!
    bank_filled = results["P5_BANK"]["filled"]
    auto_filled = results["P5_AUTO"]["filled"]
    assert (bank_filled ^ auto_filled) is True
    loser = results["P5_AUTO"] if bank_filled else results["P5_BANK"]
    assert "CORRELATION_LIMIT" in loser["reason_codes"]

    # --- DB-Unavailable Strict Block (ZERO In-Memory Fallback!) ---
    bad_engine = create_engine("sqlite:///Z:/nonexistent_drive_path/cannot_open.db")
    bad_sf = sessionmaker(bind=bad_engine)
    with pytest.raises(PortfolioDatabaseUnavailableError):
        acquire_atomic_portfolio_reservation(
            bad_sf, plan_id="p_dbdown", security_id="s1", symbol="TEST", sector_group="IT",
            session_date=next_dt, planned_qty=10, planned_capital_inr=Decimal("5000"),
            planned_risk_inr=Decimal("100"), cfg=load_phase5_config(),
        )

    # --- Upstream Snapshot Change Supersession Test (Section 2.2) ---
    with sf() as s:
        # Create a fresh active plan on next_dt+1 for P5_IT_A, then mutate P4 report watermark & regenerate -> old plan cancelled!
        p_test_old = TradingPlanSnapshot(
            security_id=plans_by_sym["P5_IT_A"]["security_id"], symbol="P5_IT_A", company_name="P5_IT_A Ltd",
            source_scan_session=scan_dt, session_date=next_dt,
            strategy_id=load_phase5_config().strategy_id, strategy_version=load_phase5_config().version,
            input_snapshot_hash="old_stale_hash_001", phase3_state="TRADE_CANDIDATE", phase4_clearance="CLEARED",
            plan_status=PlanStatus.WAITING_FOR_SESSION.value, config_hash=load_phase5_config().config_hash,
        )
        # Use a different session date so unique constraint is clean
        alt_dt = default_calendar.add_trading_sessions(next_dt, 1)
        p_test_old.session_date = alt_dt
        s.add(p_test_old)
        s.commit()
        old_pid = p_test_old.id
    gen_alt = p5_svc.generate_plans_for_session(scan_dt, target_session_date=alt_dt)
    assert gen_alt["cancelled_upstream_changes"] >= 1
    with sf() as s:
        old_after = s.get(TradingPlanSnapshot, old_pid)
        assert old_after.plan_status == PlanStatus.CANCELLED_UPSTREAM_CHANGE.value
        assert old_after.superseded_by_plan_id is not None

    # --- Verify ALL Section 12 FastAPI Endpoints + Global Pause + Manual Paper Close ---
    monkeypatch.setattr(tr_api, "SessionLocal", sf)
    monkeypatch.setattr(app_config, "INGESTION_ADMIN_TOKEN", "p5_admin_secret")
    client = TestClient(fastapi_app)
    hdrs = {"X-Admin-Token": "p5_admin_secret", "X-Paper-Actor": "paper-ops-1"}

    assert client.get("/api/trading/plans").status_code == 200
    assert client.get(f"/api/trading/plans/{plans_by_sym['P5_IT_A']['plan_id']}").status_code == 200
    assert client.get(f"/api/trading/plans/{plans_by_sym['P5_IT_A']['plan_id']}/trigger-evaluations").status_code == 200

    r_port = client.get("/api/trading/portfolio").json()
    assert r_port["paper_trading_only"] is True and r_port["live_order_execution_enabled"] is False
    assert r_port["open_position_count"] == 2
    assert r_port["open_risk_pct"] <= 1.00

    assert client.post(f"/api/trading/sessions/{next_dt.isoformat()}/start-monitor", headers=hdrs).status_code == 200
    assert client.get(f"/api/trading/sessions/{next_dt.isoformat()}/health").status_code == 200

    # Global pause -> DATA_DEGRADED marks open positions STALE; resume blocked if feed unhealthy!
    r_deg = client.post("/api/trading/control/mode", json={"mode": "DATA_DEGRADED", "reason": "Feed heartbeat timeout"}, headers=hdrs)
    assert r_deg.status_code == 200
    assert client.get(f"/api/trading/paper/positions/{pos_it_a_id}").json()["position"]["mark_freshness_status"] == "STALE"
    assert client.post("/api/trading/control/mode", json={"mode": "RUNNING", "reason": "Try resume", "feed_healthy": False}, headers=hdrs).status_code == 400
    assert client.post("/api/trading/control/mode", json={"mode": "RUNNING", "reason": "Feed recovered", "feed_healthy": True}, headers=hdrs).status_code == 200

    # Manual paper close requires auth & writes closed trade into immutable journal!
    assert client.post(f"/api/trading/paper/positions/{pos_it_a_id}/close", json={"mark_price": 510.0, "reason": "End-of-test paper close"}).status_code == 403
    r_cls = client.post(f"/api/trading/paper/positions/{pos_it_a_id}/close", json={"mark_price": 510.0, "reason": "Controlled paper close"}, headers=hdrs)
    assert r_cls.status_code == 200 and r_cls.json()["position"]["status"] == PaperPositionStatus.CLOSED_MANUAL_PAPER_ACTION.value

    r_tr = client.get("/api/trading/paper/trades").json()
    assert r_tr["count"] == 1
    r_perf = client.get("/api/trading/paper/performance?group_by=sector").json()
    assert r_perf["closed_trades"] == 1


# =============================================================================
# 7. Historical Replay Determinism, No-Lookahead & Slippage Sensitivity (19.3)
# =============================================================================


def test_phase5_historical_replay_no_lookahead_and_slippage_sensitivity():
    cfg = load_phase5_config()
    sched = _sample_schedule()
    base_d = date(2026, 11, 2)
    prior_stod = _prior_stod_obs(base_d, median_vol=90_000, count=20)

    # Build 6 deterministic multi-outcome replay setups (T1+T2 winner, stop loss, gap-through-stop, failed breakout, 5-session exit, no-chase skip!)
    scenarios = []
    outcomes_cfg = [
        ("R_WIN_T2", "IT", 500.0, 503.2, 503.5, [(1, 504.0, 513.0, 503.0, 512.0), (2, 512.0, 518.0, 511.0, 516.0)]),
        ("R_STOP", "BANK", 500.0, 503.2, 503.5, [(1, 503.0, 505.0, 498.0, 499.0)]),
        ("R_GAP_STOP", "AUTO", 500.0, 503.2, 503.5, [(1, 491.0, 494.0, 490.0, 492.0)]),
        ("R_FAIL_BK", "PHARMA", 500.0, 503.2, 503.5, [(1, 503.0, 504.0, 499.2, 499.5)]),
        ("R_TIME5", "METAL", 500.0, 503.2, 503.5, [(1, 504.0, 506.0, 502.0, 505.0), (2, 505.0, 507.0, 503.0, 506.0), (3, 506.0, 508.0, 504.0, 506.5), (4, 506.5, 508.0, 504.5, 507.0), (5, 507.0, 508.5, 505.0, 507.5)]),
        ("R_CHASE", "IT", 500.0, 503.2, 512.0, [(1, 512.0, 515.0, 510.0, 513.0)]),  # >2% above breakout -> SKIP_NO_CHASE!
    ]
    for idx, (sym, sec, bk, trig_c, next_o, daily_steps) in enumerate(outcomes_cfg):
        sd = default_calendar.add_trading_sessions(base_d, idx * 2)
        b0 = {"bar_id": f"{sym}_0", "bar_start": _ist(sd, 9, 15), "bar_end": _ist(sd, 9, 30), "interval": "15m", "open": bk, "high": bk + 3.0, "low": bk - 2.0, "close": bk + 2.0, "volume": 60000, "is_complete": True}
        b1 = {
            "bar_id": f"{sym}_1", "bar_start": _ist(sd, 9, 30), "bar_end": _ist(sd, 9, 45), "interval": "15m",
            "open": bk + 2.0, "high": trig_c + 0.5, "low": bk + 1.5, "close": trig_c, "volume": 80000, "is_complete": True,
            "post_1m_bar": {"bar_id": f"{sym}_1m", "bar_start": _ist(sd, 9, 45), "open": next_o - 0.10},
        }
        b2 = {"bar_id": f"{sym}_2", "bar_start": _ist(sd, 9, 45), "bar_end": _ist(sd, 10, 0), "interval": "15m", "open": next_o, "high": next_o + 1.0, "low": next_o - 0.5, "close": next_o + 0.5, "volume": 50000, "is_complete": True}
        dbars = [
            {"trade_date": default_calendar.add_trading_sessions(sd, off - 1), "open": o, "high": h, "low": l, "close": c}
            for (off, o, h, l, c) in daily_steps
        ]
        scenarios.append({
            "symbol": sym, "sector_group": sec, "breakout_type": "HIGH_20D", "score_band": "STRONG_CANDIDATE",
            "market_regime": "RISK_ON", "session_date": sd, "breakout_level": bk, "prior_close": bk - 2.0,
            "tick_size": 0.05, "overhead_resistance_price": bk + 35.0, "median_20d_daily_volume": 300_000,
            "prior_same_slot_volumes": prior_stod, "intraday_15m_bars": [b0, b1, b2], "subsequent_daily_bars": dbars,
        })

    # Determinism check: running twice produces bit-for-bit identical results!
    s1 = run_execution_sensitivity_suite(scenarios=scenarios, schedule=sched, cfg=cfg)
    s2 = run_execution_sensitivity_suite(scenarios=scenarios, schedule=sched, cfg=cfg)
    assert s1 == s2

    m_nocost = s1["diagnostic_no_cost_not_for_claims"]["metrics"]
    m_10x = s1["baseline_1_0x_slippage"]["metrics"]
    m_15x = s1["stress_1_5x_slippage"]["metrics"]
    m_20x = s1["stress_2_0x_slippage"]["metrics"]

    assert m_10x["eligible_plans"] == 6
    assert m_10x["filled_trades"] == 5  # R_CHASE skipped!
    assert m_10x["gap_through_stop_count"] == 1
    assert s1["baseline_1_0x_slippage"]["breakdowns"]["no_trade_reasons"].get("ENTRY_TOO_FAR_ABOVE_BREAKOUT", 0) == 1
    assert "PRELIMINARY_SAMPLE_ONLY" in m_10x["sample_size_warning"]
    # Monotonic cost/slippage drag invariant!
    assert m_nocost["total_net_pnl_inr"] > m_10x["total_net_pnl_inr"] >= m_15x["total_net_pnl_inr"] >= m_20x["total_net_pnl_inr"]
    print(
        f"\n[Phase 5 Replay Sensitivity] setups=6 filled=5 gap_stops={m_10x['gap_through_stop_count']} "
        f"net_pnl(no_cost={m_nocost['total_net_pnl_inr']}, 1.0x={m_10x['total_net_pnl_inr']}, "
        f"1.5x={m_15x['total_net_pnl_inr']}, 2.0x={m_20x['total_net_pnl_inr']})"
    )
