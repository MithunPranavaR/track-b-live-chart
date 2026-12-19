"""Comprehensive unit & integration tests for the Quant Research Factory (Migration v22)."""
from __future__ import annotations

import copy
from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.research_factory.backtest_engine import (
    PortfolioSimConfig,
    run_event_driven_portfolio_backtest,
    run_multi_tranche_grid_backtest,
)
from app.research_factory.cost_model import ResearchCostEngine, load_research_governance
from app.research_factory.data_layer import ResearchMarketPanel, SymbolSeries
from app.research_factory.models import RfExperimentRegistry
from app.research_factory.registry_service import (
    DuplicateExperimentError,
    SealedHoldoutViolationError,
    compute_experiment_config_hash,
    enforce_sealed_holdout_guard,
    ensure_global_ledger_and_backfill_trials,
    evaluate_locked_pass_gates,
    persist_experiment_run,
)
from app.research_factory.signal_library import FEATURE_CATALOG, seed_feature_registry
from app.research_factory.strategy_zoo import run_ai_researcher_idea_generator, run_skeptic_audit
from app.storage.database import Base


@pytest.fixture()
def rf_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    with Session() as s:
        yield s


def _make_synthetic_panel(n_days: int = 80, n_syms: int = 6) -> ResearchMarketPanel:
    base = date(2025, 1, 1)
    dates = [base + timedelta(days=i) for i in range(n_days)]
    symbols: dict[str, SymbolSeries] = {}
    for k in range(n_syms):
        sym = f"SYNTH{k}"
        closes = [100.0 + (i * 0.25 if k % 2 == 0 else (-0.15 * i + 10.0 * (i % 7 == 0))) for i in range(n_days)]
        closes = [max(20.0, c) for c in closes]
        opens = [closes[max(0, i - 1)] for i in range(n_days)]
        highs = [max(opens[i], closes[i]) * 1.015 for i in range(n_days)]
        lows = [min(opens[i], closes[i]) * 0.985 for i in range(n_days)]
        vols = [2_000_000] * n_days
        tvs = [closes[i] * vols[i] for i in range(n_days)]
        symbols[sym] = SymbolSeries(
            symbol=sym,
            instrument_id=f"id_{sym}",
            sector_bucket="IT" if k < 3 else "BANKS",
            dates=dates,
            date_to_idx={d: i for i, d in enumerate(dates)},
            open=opens,
            high=highs,
            low=lows,
            close=closes,
            volume=vols,
            turnover_inr=tvs,
            delivery_pct=[55.0] * n_days,
            delivery_qty=[1_100_000] * n_days,
            adv20_inr=[200_000_000.0] * n_days,
            adv20_vol=[2_000_000.0] * n_days,
            liquidity_bucket=["MID_CAP"] * n_days,
            is_circuit_day=[False] * n_days,
        )
    nifty_c = {d: 24000.0 + i * 15.0 for i, d in enumerate(dates)}
    nifty_o = {d: 24000.0 + max(0, i - 1) * 15.0 for i, d in enumerate(dates)}
    return ResearchMarketPanel(
        dataset_version="SYNTH_TEST_V1",
        trading_dates=dates,
        date_to_idx={d: i for i, d in enumerate(dates)},
        symbols=symbols,
        nifty_close=nifty_c,
        nifty_open=nifty_o,
        nifty_regime={d: "STRONG_UPTREND" for d in dates},
        breadth_above_ema20={d: 0.68 for d in dates},
        pit_members_by_date={},
        has_pit_coverage=False,
    )


def test_versioned_cost_model_cnc_mis_upstox_zerodha_and_2x_stress():
    gov = load_research_governance(force_reload=True)
    assert gov.cost_model_version == "NSE_CASH_COST_V1.0"
    assert gov.locked_gates["min_dsr"] == 0.95
    assert gov.locked_gates["max_pbo"] == 0.10

    z_cnc = ResearchCostEngine("ZERODHA", "CNC_DELIVERY")
    u_cnc = ResearchCostEngine("UPSTOX", "CNC_DELIVERY")
    z_mis = ResearchCostEngine("ZERODHA", "MIS_INTRADAY")
    z_2x = ResearchCostEngine("ZERODHA", "CNC_DELIVERY", cost_multiplier=2.0, slippage_multiplier=2.0)

    r_z = z_cnc.compute_round_trip(quantity=50, entry_price_raw=1000.0, exit_price_raw=1020.0, entry_date="2026-04-01", exit_date="2026-04-08", liquidity_bucket="LARGE_CAP")
    r_u = u_cnc.compute_round_trip(quantity=50, entry_price_raw=1000.0, exit_price_raw=1020.0, entry_date="2026-04-01", exit_date="2026-04-08", liquidity_bucket="LARGE_CAP")
    r_m = z_mis.compute_round_trip(quantity=50, entry_price_raw=1000.0, exit_price_raw=1020.0, entry_date="2026-04-01", exit_date="2026-04-01", liquidity_bucket="LARGE_CAP")
    r_2x = z_2x.compute_round_trip(quantity=50, entry_price_raw=1000.0, exit_price_raw=1020.0, entry_date="2026-04-01", exit_date="2026-04-08", liquidity_bucket="LARGE_CAP")

    assert r_z.brokerage == 0.0
    assert r_z.dp_charge == pytest.approx(15.34, abs=0.01)
    assert r_u.brokerage == 40.0
    assert r_u.dp_charge == pytest.approx(23.60, abs=0.01)
    assert r_u.total_cost_inr > r_z.total_cost_inr
    assert r_m.dp_charge == 0.0
    assert r_m.stt < r_z.stt  # 0.025% sell-only MIS vs 0.1% both sides CNC
    assert r_2x.total_cost_inr > r_z.total_cost_inr * 1.9


def test_backtest_next_open_t1_settlement_circuit_guard_and_zero_lookahead():
    panel = _make_synthetic_panel(60, 4)
    # Mark day 21 on SYNTH0 as a locked circuit day -> entry on day 21 must be skipped!
    panel.symbols["SYNTH0"].is_circuit_day[21] = True

    sigs = {
        panel.trading_dates[20]: [("SYNTH0", 10.0), ("SYNTH2", 9.0)],
        panel.trading_dates[30]: [("SYNTH0", 10.0)],
    }
    cfg = PortfolioSimConfig(
        initial_capital_inr=300_000.0,
        cash_reserve_pct=0.25,
        max_positions=4,
        max_position_pct=0.20,
        max_hold_sessions=5,
        broker_profile="ZERODHA",
        enforce_pit_membership=False,
        start_date=panel.trading_dates[0],
        end_date=panel.trading_dates[45],
    )
    res1 = run_event_driven_portfolio_backtest(panel, sigs, cfg)
    assert res1["metrics"]["skipped_orders"]["circuit_day"] >= 1
    assert all(t["entry_date"] > t["signal_date"] for t in res1["trades"])

    # Future perturbation immunity: multiply ALL bars > day 45 by 100x -> trades up to day 45 bit-for-bit identical!
    mut_panel = copy.deepcopy(panel)
    for ser in mut_panel.symbols.values():
        for i in range(46, len(ser.dates)):
            ser.open[i] *= 100.0
            ser.high[i] *= 100.0
            ser.low[i] *= 100.0
            ser.close[i] *= 100.0
    res2 = run_event_driven_portfolio_backtest(mut_panel, sigs, cfg)
    assert [(t["symbol"], t["entry_date"], t["exit_date"], t["net_pnl_inr"]) for t in res1["trades"]] == [
        (t["symbol"], t["entry_date"], t["exit_date"], t["net_pnl_inr"]) for t in res2["trades"]
    ]


def test_grid_simulator_tracks_inventory_and_skeptic_catches_tail_trap():
    panel = _make_synthetic_panel(70, 6)
    res = run_multi_tranche_grid_backtest(
        panel,
        buy_drop_pct=3.0,
        sell_rise_pct=4.0,
        anchor_mode="LAST_FILL",
        trend_filter="NONE",
        max_tranches_per_symbol=2,
        max_total_tranches=8,
        max_hold_sessions=20,
    )
    assert "grid_inventory_audit" in res["metrics"]
    inv = res["metrics"]["grid_inventory_audit"]
    assert "open_stuck_tranches_at_end" in inv
    assert "max_inventory_tied_inr" in inv
    assert "opportunity_cost_vs_nifty_pct" in inv

    # Independent Skeptic MUST flag a high-win-rate negative-skew trap!
    fake_trap_metrics = {
        "total_trades": 350,
        "trades_is": 250,
        "trades_oos": 100,
        "win_rate_pct": 78.0,
        "avg_win_pct": 2.0,
        "avg_loss_pct": -14.0,
        "gross_expectancy_pct": -0.5,
        "net_expectancy_pct": -1.2,
        "net_profit_factor": 0.65,
        "max_drawdown_pct": 24.5,
        "worst_trade_pct": -22.0,
        "cost_2x_expectancy_pct": -2.0,
    }
    ge = evaluate_locked_pass_gates(fake_trap_metrics, total_trials=600)
    sk = run_skeptic_audit(
        metrics=fake_trap_metrics,
        gate_eval=ge,
        survivorship_flag="SURVIVORSHIP_UPPER_BOUND",
        strategy_family="THRESHOLD_REEL_GRID",
        total_trials=600,
        history_years=3.1,
    )
    assert sk["verdict"] == "REJECTED"
    assert any("HIGH_WIN_RATE_TAIL_TRAP" in c for c in sk["challenges"])
    assert any("SURVIVORSHIP_UPPER_BOUND" in c for c in sk["challenges"])


def test_registry_dedup_sealed_holdout_lock_and_ai_researcher(rf_db):
    ledger = ensure_global_ledger_and_backfill_trials(rf_db)
    feats = seed_feature_registry(rf_db)
    assert len(feats) == len(FEATURE_CATALOG)

    # Sealed holdout hard-blocked during exploratory runs
    with pytest.raises(SealedHoldoutViolationError):
        enforce_sealed_holdout_guard(ledger, end_date=ledger.sealed_holdout_start, allow_sealed_holdout=False)

    # Persist an experiment that is cost-killed -> AI Researcher proposes follow-up & dedup blocks re-insert!
    cfg = {"test_key": "alpha_cost_killed", "v": 1}
    chash = compute_experiment_config_hash(cfg)
    m = {
        "total_trades": 120,
        "win_rate_pct": 52.0,
        "avg_win_pct": 2.1,
        "avg_loss_pct": -1.8,
        "gross_expectancy_pct": 0.42,
        "net_expectancy_pct": -0.05,
        "net_profit_factor": 0.95,
        "max_drawdown_pct": 11.0,
    }
    ge = evaluate_locked_pass_gates(m, total_trials=500)
    rec = persist_experiment_run(
        rf_db,
        config_hash=chash,
        experiment_kind="STAGE1_SINGLE_SIGNAL",
        strategy_family="DELIVERY_FLOW",
        title="Cost-Killed Test Signal",
        hypothesis_text="Test gross edge killed by costs.",
        economic_rationale="Delivery absorption.",
        policy_lane="CORE_5D_LONG_ONLY",
        source_origin="LIBRARY",
        dataset_version="TEST_V1",
        cost_model_version="NSE_CASH_COST_V1.0",
        broker_profile="UPSTOX",
        settlement_mode="CNC_DELIVERY",
        universe_mode="ACTIVE_UNION",
        survivorship_flag="SURVIVORSHIP_UPPER_BOUND",
        start_date=date(2024, 1, 1),
        end_date=date(2026, 6, 30),
        uses_sealed_holdout=False,
        config_dict=cfg,
        metrics=m,
        cost_decomposition={"total_cost_inr": 15000.0},
        regime_breakdown={},
        gate_eval=ge,
        skeptic_audit={"verdict": "REJECTED"},
    )
    assert rec.gate_verdict == "REJECTED_KILLED_BY_COSTS"

    # Duplicate config_hash MUST be refused!
    with pytest.raises(DuplicateExperimentError):
        persist_experiment_run(
            rf_db,
            config_hash=chash,
            experiment_kind="STAGE1_SINGLE_SIGNAL",
            strategy_family="DELIVERY_FLOW",
            title="Duplicate Attempt",
            hypothesis_text="Dup",
            economic_rationale="Dup",
            policy_lane="CORE_5D_LONG_ONLY",
            source_origin="LIBRARY",
            dataset_version="TEST_V1",
            cost_model_version="NSE_CASH_COST_V1.0",
            broker_profile="UPSTOX",
            settlement_mode="CNC_DELIVERY",
            universe_mode="ACTIVE_UNION",
            survivorship_flag="SURVIVORSHIP_UPPER_BOUND",
            start_date=date(2024, 1, 1),
            end_date=date(2026, 6, 30),
            uses_sealed_holdout=False,
            config_dict=cfg,
            metrics=m,
            cost_decomposition={},
            regime_breakdown={},
            gate_eval=ge,
            skeptic_audit={},
        )

    # AI Researcher generates follow-up idea once, and skips duplicates on second pass!
    ai1 = run_ai_researcher_idea_generator(rf_db)
    assert ai1["ideas_proposed"] >= 1
    ai2 = run_ai_researcher_idea_generator(rf_db)
    assert ai2["ideas_proposed"] == 0
    assert ai2["duplicates_skipped"] >= 1
