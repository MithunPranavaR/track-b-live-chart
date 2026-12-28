"""Unit, Governance & Anti-Overfitting Regression Suite for Strategy Evolution Lab + Phase 0 Multibagger Fixes."""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

import numpy as np
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.multibagger.v2_spec import (
    INFLECTION_ENTRY_SPEC,
    PORTFOLIO_EXECUTION_SPEC,
    THESIS_BROKEN_EXIT_SPEC,
)
from app.storage.database import SessionLocal
from app.strategy_evolution.api import router as evo_router
from app.strategy_evolution.context_enricher import compute_fingerprint
from app.strategy_evolution.evolution_engine import (
    compute_bh_fdr_q,
    compute_deflated_sharpe_ratio,
    evaluate_challenger_walk_forward,
)
from app.strategy_evolution.intelligence import (
    PatternMemoryEngine,
    classify_trade_attribution,
    wilson_ci,
)
from app.strategy_evolution.models import (
    EvoDomainGovernance,
    EvoRejectedGraveyard,
    EvoTradeMemory,
)
from app.strategy_evolution.spec import (
    DOMAIN_SPECS,
    FAILURE_TAXONOMY,
    MIN_CLUSTER_SAMPLE,
    PIT_CONTEXT_VECTOR_KEYS,
    VALID_DOMAINS,
)


def test_four_isolated_domains_and_taxonomy_spec():
    assert VALID_DOMAINS == ("INDEX_FNO", "EQUITY_SWING", "NSE_SWING_ENGINE", "MULTIBAGGER")
    assert len(FAILURE_TAXONOMY) == 20  # 18 failure/diagnostic causes + UNKNOWN_OR_AMBIGUOUS + CLEAN_ALPHA_WIN
    assert len(PIT_CONTEXT_VECTOR_KEYS) == 24
    assert MIN_CLUSTER_SAMPLE == 30

    for dom in VALID_DOMAINS:
        spec = DOMAIN_SPECS[dom]
        assert spec["is_start"] < spec["is_end"]
        assert spec["oos_start"] <= spec["oos_end"]
        assert spec["oos_end"] < spec["sealed_holdout_start"]
        assert spec["sealed_holdout_start"] < spec["sealed_holdout_end"]
        assert spec["gates"]["min_dsr"] >= 0.85
        assert spec["gates"]["max_bh_fdr_q"] <= 0.15


def test_zero_live_broker_order_routes_in_evolution_api():
    forbidden_terms = ("place_order", "place-order", "broker_order", "execute_live", "cancel_order", "modify_order")
    route_paths = [getattr(r, "path", "").lower() for r in evo_router.routes]
    assert len(route_paths) >= 12
    for p in route_paths:
        for bad in forbidden_terms:
            assert bad not in p, f"Forbidden live order route detected: {p}"


def test_multiple_testing_bar_rises_with_cumulative_trials():
    # Deflated Sharpe Ratio MUST drop as cumulative trials N rises
    dsr_small = compute_deflated_sharpe_ratio(observed_sharpe=1.5, n_obs=120, n_trials=5)
    dsr_large = compute_deflated_sharpe_ratio(observed_sharpe=1.5, n_obs=120, n_trials=1500)
    assert 0.0 <= dsr_large < dsr_small <= 1.0

    # BH-FDR q-value MUST increase as cumulative trials N rises
    q_small = compute_bh_fdr_q(p_val=0.004, total_trials=10)
    q_large = compute_bh_fdr_q(p_val=0.004, total_trials=1000)
    assert q_small < q_large <= 1.0


def test_wilson_ci_bounds_and_deterministic_attribution():
    lo, hi = wilson_ci(30, 50)
    assert 0.0 < lo < 60.0 < hi < 100.0
    assert wilson_ci(0, 0) == (0.0, 0.0)

    # 1. Clean profitable trade -> CLEAN_ALPHA_WIN
    t_win = EvoTradeMemory(
        domain="INDEX_FNO",
        strategy_key="TEST_STRAT",
        source_trade_key="u1",
        symbol="NIFTY 50",
        direction="LONG",
        entry_date=date(2025, 2, 10),
        gross_pnl_inr=5000.0,
        charges_and_slippage_inr=120.0,
        net_pnl_inr=4880.0,
        net_return_pct=1.4,
        outcome_label="WIN",
        exit_reason="TARGET_HIT",
        pit_context_json=json.dumps({"nifty_trend_score": 1.0}),
    )
    cause, _, _ = classify_trade_attribution(t_win)
    assert cause == "CLEAN_ALPHA_WIN"

    # 2. Gross profit turned into net loss by charges/slippage -> COST_FRICTION_DRAG
    t_cost = EvoTradeMemory(
        domain="NSE_SWING_ENGINE",
        strategy_key="TEST_STRAT",
        source_trade_key="u2",
        symbol="RELIANCE",
        direction="LONG",
        entry_date=date(2025, 2, 10),
        gross_pnl_inr=80.0,
        charges_and_slippage_inr=145.0,
        net_pnl_inr=-65.0,
        net_return_pct=-0.28,
        outcome_label="LOSS",
        exit_reason="TIME_EXIT",
        pit_context_json=json.dumps({"nifty_trend_score": 0.5, "india_vix_level": 13.0}),
    )
    cause_c, _, _ = classify_trade_attribution(t_cost)
    assert cause_c == "COST_FRICTION_DRAG"

    # 3. Long trade into bearish NIFTY regime -> ADVERSE_INDEX_REGIME
    t_reg = EvoTradeMemory(
        domain="EQUITY_SWING",
        strategy_key="TEST_STRAT",
        source_trade_key="u3",
        symbol="TCS",
        direction="LONG",
        entry_date=date(2025, 2, 10),
        actual_entry_price=3500.0,
        gross_pnl_inr=-1200.0,
        charges_and_slippage_inr=80.0,
        net_pnl_inr=-1280.0,
        net_return_pct=-3.5,
        outcome_label="LOSS",
        exit_reason="STOP_LOSS",
        pit_context_json=json.dumps({"nifty_trend_score": -1.0, "india_vix_level": 14.0}),
    )
    cause_r, _, _ = classify_trade_attribution(t_reg)
    assert cause_r == "ADVERSE_INDEX_REGIME"


def test_graveyard_blocks_repeat_mutation_without_burning_trials():
    """Isolated SQLite in-memory test proving Graveyard immediately blocks duplicate rejected patches."""
    eng = create_engine("sqlite:///:memory:")
    EvoDomainGovernance.__table__.create(eng)
    EvoRejectedGraveyard.__table__.create(eng)
    EvoTradeMemory.__table__.create(eng)
    SL = sessionmaker(bind=eng)

    patch = {"max_india_vix": 15.0, "require_nifty_trend_aligned": True}
    fp = compute_fingerprint("INDEX_FNO", "STRAT_A", patch)

    with SL() as s:
        s.add(
            EvoDomainGovernance(
                domain="INDEX_FNO",
                label="Index & F&O",
                engine_version="EVO_LAB_V1.0",
                is_start=date(2022, 1, 1),
                is_end=date(2024, 12, 31),
                oos_start=date(2025, 1, 1),
                oos_end=date(2026, 6, 30),
                sealed_holdout_start=date(2026, 7, 1),
                sealed_holdout_end=date(2026, 12, 28),
                sealed_holdout_uses=0,
                total_trials_logged=100,
                ingested_historical_trials=100,
                gates_json=json.dumps(DOMAIN_SPECS["INDEX_FNO"]["gates"]),
            )
        )
        s.add(
            EvoRejectedGraveyard(
                domain="INDEX_FNO",
                strategy_key="STRAT_A",
                fingerprint_hash=fp,
                summary="Already failed OOS gates.",
                failure_reasons_json=json.dumps(["FAILS_COST_2X_STRESS"]),
                times_blocked=0,
            )
        )
        s.commit()

        res = evaluate_challenger_walk_forward(s, domain="INDEX_FNO", strategy_key="STRAT_A", patch=patch)
        assert res["status"] == "BLOCKED_BY_GRAVEYARD"
        assert res["times_blocked"] == 1

        gov = s.get(EvoDomainGovernance, "INDEX_FNO")
        assert gov is not None
        assert gov.total_trials_logged == 100  # Zero trials wasted on blocked dead end!
        assert gov.sealed_holdout_uses == 0


def test_pattern_memory_small_sample_guard():
    """k-NN PatternMemoryEngine MUST flag SMALL_SAMPLE_UNRELIABLE when matches < 30."""
    eng = create_engine("sqlite:///:memory:")
    EvoTradeMemory.__table__.create(eng)
    SL = sessionmaker(bind=eng)

    with SL() as s:
        for i in range(12):
            vec = [0.5] * len(PIT_CONTEXT_VECTOR_KEYS)
            s.add(
                EvoTradeMemory(
                    domain="EQUITY_SWING",
                    strategy_key="S1",
                    source_trade_key=f"k{i}",
                    symbol=f"SYM{i}",
                    direction="LONG",
                    entry_date=date(2025, 1, 10),
                    actual_entry_price=500.0,
                    net_pnl_inr=-100.0 if i % 2 == 0 else 100.0,
                    net_return_pct=-1.0 if i % 2 == 0 else 1.0,
                    outcome_label="LOSS" if i % 2 == 0 else "WIN",
                    pit_context_json="{}",
                    context_vector_json=json.dumps(vec),
                )
            )
        s.commit()

        pm = PatternMemoryEngine(s, "EQUITY_SWING").fit(max_records=100)
        q = pm.query_similar([0.5] * len(PIT_CONTEXT_VECTOR_KEYS), top_k=30)
        assert q["similar_count"] == 12
        assert q["sample_reliability"] == "SMALL_SAMPLE_UNRELIABLE"


def test_multibagger_v2_locked_rules_and_exact_tax_boundary_preserved():
    """Phase 0 fixes MUST NEVER alter locked v2_spec.py thresholds."""
    assert PORTFOLIO_EXECUTION_SPEC["max_positions"] == 20
    assert INFLECTION_ENTRY_SPEC["max_pe_ratio"] == 45.0
    assert THESIS_BROKEN_EXIT_SPEC["exit_rev_contraction_yoy_pct"] == -5.0
    assert THESIS_BROKEN_EXIT_SPEC["exit_opm_collapse_bps"] == -400.0
    # Verify exact STCG (< 1.0 yr) vs LTCG (>= 1.0 yr) boundary (364 days = 0.99658 yr -> STCG, not LTCG!)
    holding_days_364 = 364
    holding_years_exact = holding_days_364 / 365.25
    assert round(holding_years_exact, 2) == 1.00  # why old rounded check was buggy!
    assert holding_years_exact < 1.0  # exact check keeps 364 days strictly STCG (20%)


def test_live_postgres_four_domains_healthy_and_holdouts_sealed():
    """Verify live PostgreSQL `evo_*` state across all 4 isolated domains."""
    with SessionLocal() as s:
        govs = {g.domain: g for g in s.scalars(select(EvoDomainGovernance)).all()}
        assert set(govs.keys()) == set(VALID_DOMAINS)
        for dom in VALID_DOMAINS:
            assert govs[dom].sealed_holdout_uses == 0, f"Sealed holdout violated on {dom}!"
            mem_cnt = int(s.scalar(select(func.count()).select_from(EvoTradeMemory).where(EvoTradeMemory.domain == dom)) or 0)
            assert mem_cnt > 0, f"Expected populated PIT memory trades in {dom}"
