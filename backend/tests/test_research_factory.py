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
from app.research_factory.cost_model import (
    SWING_CANONICAL_PROFILE,
    ResearchCostEngine,
    SwingScopeViolationError,
    enforce_swing_scope_lock,
    load_research_governance,
)
from app.research_factory.data_layer import (
    ResearchMarketPanel,
    SymbolSeries,
    build_canonical_10_index_reconciliation,
)
from app.research_factory.models import RfExperimentRegistry
from app.research_factory.registry_service import (
    DuplicateExperimentError,
    SealedHoldoutViolationError,
    compute_experiment_config_hash,
    compute_or_get_placebo_benchmarks,
    enforce_sealed_holdout_guard,
    ensure_global_ledger_and_backfill_trials,
    evaluate_locked_pass_gates,
    persist_experiment_run,
    reclassify_all_existing_trials,
)
from app.research_factory.signal_library import FEATURE_CATALOG, seed_feature_registry
from app.research_factory.strategy_zoo import run_ai_researcher_idea_generator, run_skeptic_audit
from app.services.nse_swing.universe_service import ensure_index_definitions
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
    # Active MIS_INTRADAY MUST be blocked by SWING_CNC_1_TO_5_SESSIONS scope lock!
    with pytest.raises(SwingScopeViolationError):
        ResearchCostEngine("ZERODHA", "MIS_INTRADAY")
    # Historical audit MIS calculation remains available ONLY behind explicit opt-in flag
    z_mis = ResearchCostEngine("ZERODHA", "MIS_INTRADAY", allow_historical_audit_mis=True)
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
    # >5D hold MUST be rejected by the Phase E1 Swing Scope Lock
    with pytest.raises(SwingScopeViolationError):
        run_multi_tranche_grid_backtest(
            panel,
            buy_drop_pct=3.0,
            sell_rise_pct=4.0,
            anchor_mode="LAST_FILL",
            trend_filter="NONE",
            max_tranches_per_symbol=2,
            max_total_tranches=8,
            max_hold_sessions=20,
        )

    # Strictly <= 5D CNC grid runs cleanly and reports full inventory audit
    res = run_multi_tranche_grid_backtest(
        panel,
        buy_drop_pct=3.0,
        sell_rise_pct=4.0,
        anchor_mode="LAST_FILL",
        trend_filter="NONE",
        max_tranches_per_symbol=2,
        max_total_tranches=8,
        max_hold_sessions=5,
    )
    assert "grid_inventory_audit" in res["metrics"]
    inv = res["metrics"]["grid_inventory_audit"]
    assert "open_stuck_tranches_at_end" in inv
    assert "max_inventory_tied_inr" in inv
    assert "opportunity_cost_vs_nifty_pct" in inv

    # Independent Skeptic MUST flag high-win-rate negative-skew trap, placebo failure & scope violation!
    fake_trap_metrics = {
        "total_trades": 350,
        "trades_is": 250,
        "trades_oos": 100,
        "win_rate_pct": 78.0,
        "avg_win_pct": 2.0,
        "avg_loss_pct": -14.0,
        "gross_expectancy_pct": -0.5,
        "net_expectancy_pct": -1.2,
        "excess_vs_placebo_net_pct": -0.8,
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
        holding_horizon_days=5,
        settlement_mode="CNC_DELIVERY",
    )
    assert sk["verdict"] == "REJECTED"
    assert any("HIGH_WIN_RATE_TAIL_TRAP" in c for c in sk["challenges"])
    assert any("SURVIVORSHIP_UPPER_BOUND" in c for c in sk["challenges"])
    assert any("FAILS_RANDOM_PLACEBO" in c for c in sk["challenges"])

    # Skeptic MUST catch any out-of-scope >5D or MIS submission
    sk_bad_scope = run_skeptic_audit(
        metrics=fake_trap_metrics,
        gate_eval=ge,
        survivorship_flag="PIT_VERIFIED",
        strategy_family="MOMENTUM_TREND",
        total_trials=600,
        history_years=3.1,
        holding_horizon_days=20,
        settlement_mode="MIS_INTRADAY",
    )
    assert sk_bad_scope["verdict"] == "REJECTED"
    assert any("SCOPE_VIOLATION" in c for c in sk_bad_scope["challenges"])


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

    # AI Researcher generates follow-up idea once (strictly <= 5D CNC!), and skips duplicates on second pass!
    ai1 = run_ai_researcher_idea_generator(rf_db)
    assert ai1["ideas_proposed"] >= 1
    ai2 = run_ai_researcher_idea_generator(rf_db)
    assert ai2["ideas_proposed"] == 0
    assert ai2["duplicates_skipped"] >= 1


def test_phase_e1_swing_scope_lock_reclassification_placebo_and_50_features(rf_db):
    # 1. Scope lock rejects >5D and MIS
    enforce_swing_scope_lock(max_hold_sessions=5, settlement_mode="CNC_DELIVERY")
    with pytest.raises(SwingScopeViolationError):
        enforce_swing_scope_lock(max_hold_sessions=10, settlement_mode="CNC_DELIVERY")
    with pytest.raises(SwingScopeViolationError):
        enforce_swing_scope_lock(max_hold_sessions=1, settlement_mode="MIS_INTRADAY")

    # 2. Portfolio backtester rejects >5D when enforce_swing_scope=True
    panel = _make_synthetic_panel(60, 4)
    sigs = {panel.trading_dates[10]: [("SYNTH0", 1.0)]}
    with pytest.raises(SwingScopeViolationError):
        run_event_driven_portfolio_backtest(
            panel, sigs, PortfolioSimConfig(max_hold_sessions=15, broker_profile="ZERODHA", enforce_pit_membership=False)
        )

    # 3. 50 registered features including transparent missing-feed flags
    assert len(FEATURE_CATALOG) >= 50
    exec_entries = [f for f in FEATURE_CATALOG if f.data_status == "EXECUTABLE"]
    missing_entries = [f for f in FEATURE_CATALOG if f.data_status != "EXECUTABLE"]
    assert len(exec_entries) >= 46
    assert len(missing_entries) >= 4

    # 4. Matched-horizon 1D..5D placebo benchmarks persist cleanly on RfGlobalLedger
    ledger = ensure_global_ledger_and_backfill_trials(rf_db)
    pl = compute_or_get_placebo_benchmarks(rf_db, panel, broker_profile="ZERODHA", force_recompute=True)
    for h in ("1D", "2D", "3D", "4D", "5D"):
        assert h in pl
        assert "gross_expectancy_pct" in pl[h]
        assert "net_expectancy_pct" in pl[h]

    # 5. Reclassification separates >5D positional & MIS runs transparently with zero deletions
    def _add_rec(key: str, title: str, kind: str, fam: str, settle: str, cfg: dict):
        ge = evaluate_locked_pass_gates({"total_trades": 50, "net_expectancy_pct": -0.2}, total_trials=100)
        return persist_experiment_run(
            rf_db,
            config_hash=compute_experiment_config_hash({"k": key, **cfg}),
            experiment_kind=kind,
            strategy_family=fam,
            title=title,
            hypothesis_text="Test reclassification.",
            economic_rationale="Audit test.",
            policy_lane="CORE_5D_LONG_ONLY",
            source_origin="LIBRARY",
            dataset_version="TEST_V1",
            cost_model_version="NSE_CASH_COST_V1.0",
            broker_profile="ZERODHA",
            settlement_mode=settle,
            universe_mode="CANONICAL_10_INDICES",
            survivorship_flag="SURVIVORSHIP_UPPER_BOUND",
            start_date=date(2024, 1, 1),
            end_date=date(2026, 6, 30),
            uses_sealed_holdout=False,
            config_dict=cfg,
            metrics={"total_trades": 50, "net_expectancy_pct": -0.2},
            cost_decomposition={},
            regime_breakdown={},
            gate_eval=ge,
            skeptic_audit={"verdict": "REJECTED"},
            holding_horizon_days=cfg.get("hold_sessions") or cfg.get("max_hold_sessions") or 5,
        )

    r_pos = _add_rec("pos20", "Momentum 20D Hold", "STAGE2_STRATEGY_ZOO", "MOMENTUM_TREND", "CNC_DELIVERY", {"max_hold_sessions": 20})
    r_mis = _add_rec("mis1", "ORB MIS Intraday", "STAGE2_STRATEGY_ZOO", "INTRADAY_ORB", "MIS_INTRADAY", {"max_hold_sessions": 1})
    r_grid = _add_rec("grid5", "Grid 5D Swing", "STAGE2_STRATEGY_ZOO", "THRESHOLD_REEL_GRID", "CNC_DELIVERY", {"max_hold_sessions": 5})
    r_sw = _add_rec("sw5", "Swing 5D Breakout", "STAGE2_STRATEGY_ZOO", "BREAKOUT_CONTINUATION", "CNC_DELIVERY", {"max_hold_sessions": 5})
    before_count = rf_db.query(RfExperimentRegistry).count()

    cls = reclassify_all_existing_trials(rf_db)
    after_count = rf_db.query(RfExperimentRegistry).count()
    assert after_count == before_count  # Zero deletions!
    assert rf_db.get(RfExperimentRegistry, r_pos.experiment_id).scope_category == "POSITIONAL_OUT_OF_SCOPE"
    assert rf_db.get(RfExperimentRegistry, r_mis.experiment_id).scope_category == "INTRADAY_OUT_OF_SCOPE"
    assert rf_db.get(RfExperimentRegistry, r_grid.experiment_id).scope_category == "EXPERIMENTAL_GRID_SWING"
    assert rf_db.get(RfExperimentRegistry, r_sw.experiment_id).scope_category == "SWING_1_TO_5D"
    assert cls["canonical_profile"] == SWING_CANONICAL_PROFILE

    # 6. Canonical 10-index reconciliation check
    ensure_index_definitions(rf_db)
    recon = build_canonical_10_index_reconciliation(rf_db)
    assert recon["canonical_10_indices_locked"] is True
    assert recon["active_index_count"] == 10
    assert recon["reconciles_100_pct"] is True


def test_phase_e2_multi_seed_placebo_intraday_entry_and_loss_diagnostics(rf_db):
    from datetime import time as dt_time

    from app.research_factory.loss_diagnostics import (
        LOSS_FACTOR_NAMES,
        compute_15_factor_loss_attribution,
        verify_indian_broker_contract_notes,
    )
    from app.research_factory.placebo_engine import (
        compute_multi_seed_placebo_distribution,
        score_strategy_against_placebo,
    )
    from app.research_factory.signal_library import PrecomputedIndicators
    from app.research_factory.swing_entry_engine import (
        Intraday15mStore,
        IntradayBar15m,
        simulate_intraday_entry_variant,
    )

    panel = _make_synthetic_panel(60, 6)
    # 1. Multi-seed placebo distribution & holding-period-matched scoring
    ms_pl = compute_multi_seed_placebo_distribution(
        rf_db, panel, broker_profile="ZERODHA", seeds=(101, 202, 303, 404), force_recompute=True
    )
    assert ms_pl["n_seeds"] == 4
    for hk in ("1D", "2D", "3D", "4D", "5D"):
        assert hk in ms_pl["by_horizon"]
        assert "net_mean_pct" in ms_pl["by_horizon"][hk]
        assert "net_p95_pct" in ms_pl["by_horizon"][hk]
    scored = score_strategy_against_placebo(
        gross_expectancy_pct=0.5,
        net_expectancy_pct=0.1,
        trades=[{"holding_sessions": 2}, {"holding_sessions": 5}],
        multi_seed_dist=ms_pl,
    )
    assert scored["avg_holding_sessions"] == 3.5
    assert "placebo_z_score" in scored

    # 2. Zero-lookahead 15m intraday swing entry engine (Variants A, B, C, F)
    bars_map: dict[tuple[str, date], list[IntradayBar15m]] = {}
    tod_med: dict[tuple[str, date, dt_time], float] = {}
    for sym, ser in panel.symbols.items():
        for i, td in enumerate(ser.dates):
            op = ser.open[i]
            day_bars = []
            for k in range(10):
                t_m = 15 + k * 15
                hh, mm = 9 + (t_m // 60), t_m % 60
                bt = dt_time(hh, mm)
                # Make bar 2 break above bar 0 high so Variant C confirms on k=2 -> MUST fill at bar k=3 open!
                bo = op * (1.0 + 0.002 * k)
                bc = op * (1.0 + 0.003 * (k + 1))
                bh = max(bo, bc) * 1.002
                bl = min(bo, bc) * 0.998
                vol = 500_000 if k == 2 else 100_000
                day_bars.append(IntradayBar15m(bt, k * 15, bo, bh, bl, bc, vol, (bo + bc) / 2.0))
                tod_med[(sym, td, bt)] = 100_000.0
            bars_map[(sym, td)] = day_bars

    store = Intraday15mStore(
        bars_by_sym_date=bars_map,
        dates_by_sym={s: list(ser.dates) for s, ser in panel.symbols.items()},
        tod_median_vol=tod_med,
        total_bars=60 * 6 * 10,
        symbols_count=6,
        sessions_count=60,
        min_date=panel.trading_dates[0],
        max_date=panel.trading_dates[-1],
    )
    ind = PrecomputedIndicators(panel)
    cands = {panel.trading_dates[25]: [("SYNTH0", 10.0), ("SYNTH2", 9.0)], panel.trading_dates[35]: [("SYNTH0", 10.0)]}

    # Must reject >5D holds
    with pytest.raises(SwingScopeViolationError):
        simulate_intraday_entry_variant(panel, ind, store, cands, variant_code="C", max_hold_sessions=10)

    res_a = simulate_intraday_entry_variant(panel, ind, store, cands, variant_code="A", max_hold_sessions=5)
    res_c = simulate_intraday_entry_variant(panel, ind, store, cands, variant_code="C", max_hold_sessions=5)
    assert res_a["metrics"]["avg_entry_delay_minutes"] == 0.0
    assert res_c["metrics"]["avg_entry_delay_minutes"] > 0.0  # Confirmed on k>=1, filled strictly at k+1 open!
    assert res_c["metrics"]["total_trades"] >= 1
    assert all(1 <= t["holding_sessions"] <= 5 for t in res_c["trades"])

    # 3. 15-Factor Loss Attribution & Indian Broker Contract-Note Verification (6/6 exact match)
    cn = verify_indian_broker_contract_notes()
    assert len(cn) == 6
    assert all(r["contract_note_verified"] for r in cn)

    la = compute_15_factor_loss_attribution(
        trades=res_a["trades"],
        cost_decomposition=res_a["cost_decomposition"],
        regime_breakdown=res_a["regime_breakdown"],
        skipped_orders=res_a["metrics"]["skipped_orders"],
        panel=panel,
        matched_placebo_net_pct=-0.10,
    )
    assert len(la["factors"]) == len(LOSS_FACTOR_NAMES) == 15
    assert "dominant_failure_cause" in la


def test_phase_e26_risk_envelope_strict_5d_partition_loss_and_200seed_controls():
    from app.research_factory.backtest_engine import enforced_swing_risk_envelope_config
    from app.research_factory.loss_diagnostics import compute_15_factor_loss_attribution
    from app.research_factory.placebo_engine import (
        compute_date_clustered_block_bootstrap,
        run_200_seed_candidate_controls,
    )

    panel = _make_synthetic_panel(80, 10)
    # Inject a consecutive circuit lock on SYNTH0 on days 24..28 to verify strict <=5D forced exit!
    s0 = panel.symbols["SYNTH0"]
    for idx in range(24, 29):
        s0.is_circuit_day[idx] = True

    sigs = {
        panel.trading_dates[i]: [(f"SYNTH{k}", 10.0 - k) for k in range(6)]
        for i in range(18, 65, 2)
    }
    cfg = enforced_swing_risk_envelope_config(
        broker_profile="ZERODHA",
        max_hold_sessions=5,
        stop_pct=4.0,
        target_pct=6.5,
        start_date=panel.trading_dates[15],
        end_date=panel.trading_dates[-1],
    )
    res = run_event_driven_portfolio_backtest(panel, sigs, cfg)
    m = res["metrics"]
    ra = m["risk_envelope_audit"]
    ha = m["holding_period_audit"]
    pa = m["partition_audit"]

    # 1. ENFORCED_SWING_RISK_ENVELOPE_V1 invariants (planned vs realized tail risk strictly separated!)
    assert ra["risk_profile_name"] == "ENFORCED_SWING_RISK_ENVELOPE_V1"
    assert ra["zero_unexplained_breaches"] is True
    assert ra["planned_stop_distance_risk"]["planned_envelope_zero_breaches"] is True
    assert "realized_tail_and_gap_risk" in ra
    assert ra["observed_max_concurrent_positions"] <= 3
    assert ra["observed_max_single_trade_stop_risk_pct"] <= 0.50 + 1e-4
    assert ra["observed_max_aggregate_open_risk_pct"] <= 1.00 + 1e-4
    assert ra["observed_max_entry_cost_basis_deployed_pct"] <= 75.05

    # 2. Honest circuit handling: zero synthetic Day-5 fills; all executable trades <=5D, circuit-delayed trades flagged!
    assert ha["synthetic_day5_circuit_fills_count"] == 0
    assert ha["max"] <= 5
    assert ha["gt_5_sessions_count"] == 0
    assert all(1 <= t["holding_sessions"] <= 5 for t in res["trades"] if not t.get("circuit_exit_delayed"))
    assert all((t["entry_price_raw"] * t["quantity"]) >= 10_000.0 for t in res["trades"])
    assert all(t["exit_reason"] != "CIRCUIT_LOCKED_FORCED_EXIT_D5" for t in res["trades"])

    # 3. Exact 100% IS + Purge Embargo + OOS partition reconciliation
    assert pa["partition_reconciles_100_pct"] is True
    assert pa["trades_is"] + pa["trades_purge_embargo"] + pa["trades_oos"] == m["total_trades"]

    # 4. Mutually exclusive primary loss attribution sums to 100% of losing trades & losing ₹
    la = compute_15_factor_loss_attribution(
        trades=res["trades"],
        cost_decomposition=res["cost_decomposition"],
        regime_breakdown=res["regime_breakdown"],
        skipped_orders=m["skipped_orders"],
        panel=panel,
    )
    assert la["primary_reconciles_100_pct"] is True
    assert la["overlapping_secondary_tags"]["is_additive"] is False
    assert sum(x["affected_count"] for x in la["exclusive_primary_causes"]) == la["losing_trades_count"]
    assert abs(sum(x["primary_loss_inr"] for x in la["exclusive_primary_causes"]) - la["total_losing_pnl_inr"]) <= 0.15

    # 5. Date-clustered block bootstrap & 15m-restricted multi-control randomization
    boot = compute_date_clustered_block_bootstrap(res["trades"], n_boot=200, seed=42)
    assert boot["n_trades"] == m["total_trades"]
    assert boot["ci95_lo_pct"] is not None
    allowed_pairs = {(sym, td) for sym, ser in panel.symbols.items() for td in ser.dates if sym in ("SYNTH0", "SYNTH1", "SYNTH2", "SYNTH3")}
    ctrl = run_200_seed_candidate_controls(
        panel, res["trades"], broker_profile="ZERODHA", stop_pct=4.0, target_pct=6.5, max_hold_sessions=5, n_seeds=20,
        allowed_sym_dates=allowed_pairs,
    )
    assert ctrl["restricted_to_15m_symbol_days"] is True
    assert ctrl["control_a_broad_200seed_hold_matched"]["n_seeds"] == 20
    assert "stock_selection_alpha_vs_same_dates_pct" in ctrl["control_b_same_entry_dates_equal_weight"]
    assert ctrl["control_d_identical_stop_target_200seed"]["n_seeds"] == 20


def test_unselected_15m_backfill_guards_and_rate_limiter() -> None:
    """Verify 15m unselected backfill enforces sealed holdout boundary, <=28d chunks, and rate pacing."""
    from app.quant_research.intraday_data import (
        UpstoxSlidingWindowRateLimiter,
        acquire_unselected_discovery_15m_upstox,
    )

    # 1. Sealed holdout boundary hard-blocked (>= 2026-07-01)
    with pytest.raises(ValueError, match="SEALED_HOLDOUT_VIOLATION"):
        acquire_unselected_discovery_15m_upstox(None, start_date=date(2026, 6, 1), end_date=date(2026, 7, 1))  # type: ignore[arg-type]

    # 2. >28d chunk hard-blocked per Upstox V3 monthly-or-smaller rule
    with pytest.raises(ValueError, match="monthly-or-smaller"):
        acquire_unselected_discovery_15m_upstox(None, start_date=date(2023, 11, 10), end_date=date(2026, 6, 30), step_days=35)  # type: ignore[arg-type]

    # 3. Rate limiter acquires cleanly within cap
    lim = UpstoxSlidingWindowRateLimiter(max_per_sec=10, max_per_min=100, max_per_30m=1850)
    assert lim.acquire() is True
    assert lim.acquire() is True
    assert lim.total_acquired == 2


def test_forward_shadow_ledger_post_holdout_append_only_and_dual_broker(tmp_path) -> None:
    """Verify Forward Execution Shadow Ledger blocks Dec 4-18 holdout, stays append-only, separates Zerodha vs Upstox, and handles circuits honestly."""
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from app.research_factory.forward_shadow import (
        build_forward_shadow_report,
        capture_forward_shadow_session,
        enforce_post_holdout_shadow_date,
        mark_forward_shadow_exits,
    )
    from app.research_factory.models import RfForwardShadowLedger, RfForwardShadowSession, RfGlobalLedger
    from app.research_factory.registry_service import SealedHoldoutViolationError
    from app.storage.database import Base

    # 1. Sealed holdout strictly blocked (NEVER replay Dec 4 signals on Dec 5-18!)
    for forbidden in (date(2026, 7, 1), date(2026, 12, 4), date(2026, 12, 5), date(2026, 12, 18)):
        with pytest.raises(SealedHoldoutViolationError):
            enforce_post_holdout_shadow_date(forbidden)
    enforce_post_holdout_shadow_date(date(2026, 12, 21))

    # 2. Isolated in-memory SQLite DB to test full append-only capture + circuit exit + dual-broker separation
    eng = create_engine("sqlite:///:memory:")
    for tbl in (RfGlobalLedger.__table__, RfForwardShadowSession.__table__, RfForwardShadowLedger.__table__):
        tbl.create(eng)
    TestSess = sessionmaker(bind=eng)

    with TestSess() as s:
        cands = [
            {
                "symbol": "TESTWIN",
                "instrument_key": "NSE_EQ|INE001",
                "sector_bucket": "IT",
                "liquidity_bucket": "LARGE_CAP",
                "v3_score": 82.0,
                "v3_verdict": "ENTRY_READY",
                "trigger_price": 1000.0,
                "stop_price": 965.0,
                "target_1_price": 1065.0,
                "target_2_price": 1100.0,
                "signal_reason": "Frozen v3.0 test candidate",
            },
            {
                "symbol": "TESTCIRC",
                "instrument_key": "NSE_EQ|INE002",
                "sector_bucket": "METALS",
                "liquidity_bucket": "MID_CAP",
                "v3_score": 78.0,
                "v3_verdict": "ENTRY_READY",
                "trigger_price": 500.0,
                "stop_price": 480.0,
                "target_1_price": 535.0,
                "signal_reason": "Upper-circuit lock candidate",
            },
        ]
        quotes = {
            "NSE_EQ|INE001": {
                "quote_quality_status": "LIVE_FULL_DEPTH_L1_L5",
                "ltp": 1002.0,
                "open_0915_price": 1001.0,
                "best_bid": 1001.5,
                "best_ask": 1002.5,
                "bid_qty": 500,
                "ask_qty": 500,
                "quoted_spread_bps": 9.98,
                "depth": {
                    "buy": [{"price": 1001.5, "quantity": 500}],
                    "sell": [{"price": 1002.5, "quantity": 500}],
                },
            },
            "NSE_EQ|INE002": {
                "quote_quality_status": "LIVE_ONE_SIDED_BOOK",
                "ltp": 525.0,
                "open_0915_price": 525.0,
                "best_bid": 525.0,
                "best_ask": None,
                "bid_qty": 50000,
                "ask_qty": None,
                "quoted_spread_bps": None,
                "depth": {"buy": [{"price": 525.0, "quantity": 50000}], "sell": []},
            },
        }
        cap = capture_forward_shadow_session(
            s, session_date=date(2026, 12, 21), quotes_override=quotes, candidates_override=cands
        )
        assert cap["status"] == "CAPTURED"
        assert cap["admitted_count"] == 1
        assert cap["unfilled_count"] == 1
        assert cap["execution_mode"] == "LIVE_MARKET_SHADOW_SIMULATION"

        # Day 2: TESTWIN hits lower-circuit lock while stop is breached -> MUST log EXIT_UNFILLED_CIRCUIT (zero synthetic fill!)
        m1 = mark_forward_shadow_exits(
            s,
            observation_date=date(2026, 12, 22),
            ohlc_override={"TESTWIN": {"open": 950.0, "high": 950.0, "low": 950.0, "close": 950.0, "lower_circuit_locked": True}},
        )
        assert m1["unfilled_circuit_count"] == 1
        assert m1["closed_count"] == 0

        # Day 3: Market unlocks -> MUST close at actual executable Open (940.0)
        m2 = mark_forward_shadow_exits(
            s,
            observation_date=date(2026, 12, 23),
            ohlc_override={"TESTWIN": {"open": 940.0, "high": 955.0, "low": 935.0, "close": 948.0, "lower_circuit_locked": False}},
        )
        assert m2["closed_count"] == 1

        # Verify strict append-only sequence for TESTWIN: seq 1 (SIGNAL_CAPTURED) -> 2 (ENTRY_SIMULATED_FILLED) -> 3 (EXIT_UNFILLED_CIRCUIT) -> 4 (EXIT_OBSERVED_CLOSED)
        rows = s.scalars(
            select(RfForwardShadowLedger)
            .where(RfForwardShadowLedger.symbol == "TESTWIN")
            .order_by(RfForwardShadowLedger.sequence_no.asc())
        ).all()
        assert [r.sequence_no for r in rows] == [1, 2, 3, 4]
        assert [r.event_type for r in rows] == [
            "SIGNAL_CAPTURED",
            "ENTRY_SIMULATED_FILLED",
            "EXIT_UNFILLED_CIRCUIT",
            "EXIT_OBSERVED_CLOSED",
        ]
        closed = rows[-1]
        assert closed.exit_status == "CLOSED_CIRCUIT_DELAYED_ACTUAL_OPEN"
        assert closed.observable_exit_price == 940.0
        assert closed.unfilled_exit_days == 1
        # Primary Zerodha CNC vs Secondary Upstox CNC strictly separated and Upstox costs > Zerodha costs!
        assert closed.zerodha_brokerage_inr == 0.0
        assert closed.upstox_brokerage_inr == 40.0
        assert closed.upstox_total_cost_inr > closed.zerodha_total_cost_inr
        assert closed.zerodha_net_pnl_inr > closed.upstox_net_pnl_inr

        rep = build_forward_shadow_report(s, artifact_dir=tmp_path)
        assert rep["trading_edge_verdict"] == "NO_VALIDATED_SWING_TRADING_EDGE"
        assert rep["sealed_holdout_governance"]["dec4_signals_replayed_on_dec5_18"] is False
        assert rep["sealed_holdout_governance"]["pre_boundary_records_count"] == 0
        assert rep["broker_execution_estimates_strictly_separate"]["never_merged_guarantee"] is True
        assert rep["broker_execution_estimates_strictly_separate"]["primary_benchmark_zerodha_cnc"]["closed_trades"] == 1
        assert rep["broker_execution_estimates_strictly_separate"]["secondary_comparison_upstox_cnc"]["closed_trades"] == 1

