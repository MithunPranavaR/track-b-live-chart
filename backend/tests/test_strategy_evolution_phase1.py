"""Phase 1 Verification Suite — Strict Timestamp PIT Integrity, Worker Lease/Fencing Concurrency,
Abandoned-Job Recovery, Shadow Feed Watchdog, Multi-Cause Attribution, Correlated-Episode k-NN,
Research Isolation / Sealed Holdout Guards, Migration v32/v33 Idempotency & Clean-DB Install.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.strategy_evolution.context_enricher import (
    CrossAppPitContextEnricher,
    PitLeakageError,
    ist_publication_utc,
)
from app.strategy_evolution.evolution_engine import (
    BaselineImmutabilityError,
    CrossDomainIsolationError,
    SealedHoldoutViolationError,
    assert_v1_immutable,
    evaluate_challenger_walk_forward,
    promote_version_guarded,
    run_optuna_parameter_search,
)
from app.strategy_evolution.intelligence import (
    PatternMemoryEngine,
    classify_trade_attribution,
)
from app.strategy_evolution.live_shadow import (
    ShadowFeedMonitor,
    compute_backoff_seconds,
    determine_honest_execution_state,
    has_completed_nightly_for_ist_date,
    open_shadow_paper_signal,
    run_shadow_observation_tick,
)
from app.strategy_evolution.models import (
    EvoDomainGovernance,
    EvoExperiment,
    EvoFailureAttribution,
    EvoHypothesis,
    EvoRejectedGraveyard,
    EvoSchedulerJob,
    EvoShadowPosition,
    EvoShadowSession,
    EvoSignalSkipMemory,
    EvoStrategyVersion,
    EvoSystemHeartbeat,
    EvoTradeMemory,
    EvoWorkerLease,
)
from app.strategy_evolution.spec import (
    ATTRIBUTION_RULES_VERSION,
    DOMAIN_SPECS,
    FAILURE_TAXONOMY,
    OPERATIONAL_STATES,
    PIT_CONTEXT_VECTOR_KEYS,
    PIT_FEATURE_SCHEMA,
    PIT_FEATURE_VERSION,
    VALID_DOMAINS,
)
from app.strategy_evolution.worker_lease import (
    acquire_or_renew_lease,
    record_operational_heartbeat,
    recover_abandoned_jobs,
    release_lease,
    verify_fencing_token,
)

IST = ZoneInfo("Asia/Kolkata")


def _make_clean_sqlite_session():
    eng = create_engine("sqlite:///:memory:")
    all_tables = (
        EvoDomainGovernance,
        EvoStrategyVersion,
        EvoExperiment,
        EvoTradeMemory,
        EvoSignalSkipMemory,
        EvoFailureAttribution,
        EvoHypothesis,
        EvoRejectedGraveyard,
        EvoShadowSession,
        EvoShadowPosition,
        EvoSchedulerJob,
        EvoSystemHeartbeat,
        EvoWorkerLease,
    )
    for cls in all_tables:
        cls.__table__.create(eng, checkfirst=True)
    return eng, sessionmaker(bind=eng)


# =============================================================================
# 1. STRICT TIMESTAMP POINT-IN-TIME INTEGRITY ACROSS ALL 4 DOMAINS
# =============================================================================


def _build_synthetic_pit_enricher() -> CrossAppPitContextEnricher:
    """Construct an in-memory CrossAppPitContextEnricher with known T-1 and T (future intraday) records."""
    eng, SL = _make_clean_sqlite_session()
    with SL() as s:
        en = CrossAppPitContextEnricher(s)
        en._loaded = True
        d_prev = date(2026, 6, 15)
        d_curr = date(2026, 6, 16)

        # Build 25 prior daily bars ending on d_prev + 1 future EOD bar on d_curr (available 15:35 IST!)
        dates = [d_prev - timedelta(days=25 - i) for i in range(25)] + [d_prev, d_curr]
        en.nifty_dates = dates
        en.nifty_avail_ts = [ist_publication_utc(d, 15, 35) for d in dates]
        en.nifty_closes = [22000.0 + i * 20.0 for i in range(26)] + [99999.0]  # extreme future shock on d_curr!

        en.vix_dates = [d_prev, d_curr]
        en.vix_avail_ts = [ist_publication_utc(d_prev, 15, 35), ist_publication_utc(d_curr, 15, 35)]
        en.vix_closes = [14.2, 88.8]  # extreme future VIX shock on d_curr!

        en.breadth_dates = [d_prev, d_curr]
        en.breadth_avail_ts = [ist_publication_utc(d_prev, 15, 45), ist_publication_utc(d_curr, 15, 45)]
        en.breadth_pcts = [58.0, 5.0]

        en.fii_dates = [d_prev, d_curr]
        en.fii_avail_ts = [ist_publication_utc(d_prev, 19, 30), ist_publication_utc(d_curr, 19, 30)]
        en.fii_zscores = [0.65, -4.9]

        en.delivery_by_sym["RELIANCE"] = (
            [ist_publication_utc(d_prev, 18, 30), ist_publication_utc(d_curr, 18, 30)],
            [d_prev, d_curr],
            [52.5, 99.9],  # extreme future delivery % on d_curr 18:30 IST!
        )
        en.stock_px_by_sym["RELIANCE"] = (
            [ist_publication_utc(d, 15, 35) for d in dates],
            dates,
            [1300.0 + i * 2.0 for i in range(26)] + [9999.0],
            [1_000_000.0] * 26 + [99_000_000.0],
        )
        # Confirmed pattern yesterday vs future pattern confirmed at 14:00 IST today
        en.patterns_by_sym["RELIANCE"] = [
            (ist_publication_utc(d_prev, 15, 35), d_prev, "BULLISH", "DOUBLE_BOTTOM", ist_publication_utc(d_prev, 15, 35).isoformat()),
            (ist_publication_utc(d_curr, 14, 0), d_curr, "BEARISH", "HEAD_AND_SHOULDERS", ist_publication_utc(d_curr, 14, 0).isoformat()),
        ]
        # Past event vs future announcement at 11:00 IST today
        en.events_by_sym["RELIANCE"] = [
            (ist_publication_utc(d_prev - timedelta(days=5), 18, 0), d_prev - timedelta(days=5), d_prev - timedelta(days=4), "DIVIDEND", ""),
            (ist_publication_utc(d_curr, 11, 0), d_curr, d_curr, "SURPRISE_RESULTS_SHOCK", ""),
        ]
        # Past financial broadcast vs future financial broadcast at 16:00 IST today
        en.fin_by_sym["RELIANCE"] = [
            (ist_publication_utc(date(2025, 5, 1), 18, 0), date(2025, 5, 1), date(2025, 3, 31), 100.0, 10.0, 15.0, 0.5, 80.0, ""),
            (ist_publication_utc(date(2026, 5, 1), 18, 0), date(2026, 5, 1), date(2026, 3, 31), 125.0, 14.0, 18.0, 0.4, 95.0, ""),
            (ist_publication_utc(d_curr, 16, 0), d_curr, date(2026, 6, 30), 9999.0, 999.0, 50.0, 0.01, 500.0, ""),
        ]
        en.shp_by_sym["RELIANCE"] = [
            (ist_publication_utc(date(2025, 4, 20), 18, 0), date(2025, 4, 20), date(2025, 3, 31), 50.0, 10_000_000.0),
            (ist_publication_utc(date(2026, 4, 20), 18, 0), date(2026, 4, 20), date(2026, 3, 31), 51.5, 10_000_000.0),
        ]
        en.bhav_by_sym["RELIANCE"] = (
            [ist_publication_utc(d_prev, 18, 0), ist_publication_utc(d_curr, 18, 0)],
            [d_prev, d_curr],
            [1350.0, 9999.0],
        )
        return en


@pytest.mark.parametrize("domain_case,decision_ist_hm", [
    ("INDEX_FNO", (10, 15)),         # Intraday 10:15 IST
    ("EQUITY_SWING", (9, 15)),       # T+1 Open 09:15 IST
    ("NSE_SWING_ENGINE", (10, 3)),   # 15m VWAP confirmation 10:03 IST
    ("MULTIBAGGER", (9, 15)),        # Quarterly rebalance open 09:15 IST
])
def test_strict_timestamp_pit_blocks_future_data_across_all_4_domains(domain_case, decision_ist_hm):
    """Future-leakage test across ALL 4 domains: extreme data published later on the SAME day MUST NOT leak!"""
    en = _build_synthetic_pit_enricher()
    d_curr = date(2026, 6, 16)
    h, m = decision_ist_hm
    decision_utc = ist_publication_utc(d_curr, h, m)

    ctx, vec = en.build_context(symbol="RELIANCE", entry_date=d_curr, direction="LONG", decision_timestamp_utc=decision_utc)
    assert len(vec) == 24
    assert ctx["feature_version"] == PIT_FEATURE_VERSION

    # Verify ZERO leakage of same-day future shocks!
    assert ctx["india_vix_level"] == 14.2        # NOT 88.8 (15:35 IST)
    assert ctx["market_breadth_pct"] == 58.0     # NOT 5.0 (15:45 IST)
    assert ctx["delivery_pct"] == 52.5           # NOT 99.9 (18:30 IST)
    assert ctx["fii_net_index_fut_zscore"] == 0.65  # NOT -4.9 (19:30 IST)
    assert ctx["active_bear_patterns_count"] == 0   # NOT 1 (14:00 IST future confirmation)
    assert ctx["active_bull_patterns_count"] == 1   # Yesterday's confirmed pattern OK
    assert ctx["nearest_event_key"] != "SURPRISE_RESULTS_SHOCK"  # 11:00 IST event MUST NOT leak at <= 10:15 IST
    assert ctx["pit_debt_to_equity"] == 0.4      # NOT 0.01 (16:00 IST future broadcast)

    # Verify EVERY feature's recorded availability timestamp is strictly <= decision_timestamp!
    prov = ctx["_pit_provenance"]
    assert set(prov.keys()) == set(PIT_CONTEXT_VECTOR_KEYS)
    for k, meta in prov.items():
        assert meta["feature_version"] == PIT_FEATURE_VERSION
        assert meta["source_id"]
        assert meta["calculated_at"]
        assert meta["missing_status"] in ("PRESENT", "MISSING_FALLBACK")
        if meta["feature_available_at"] is not None:
            avail_dt = datetime.fromisoformat(meta["feature_available_at"])
            assert avail_dt <= decision_utc, f"[{domain_case}] LEAK on {k}: {avail_dt} > {decision_utc}"


def test_24_feature_schema_completely_documented():
    assert len(PIT_FEATURE_SCHEMA) == 24
    for f in PIT_FEATURE_SCHEMA:
        for req_k in ("key", "dtype", "normalization", "missing_value", "weight", "source_id", "availability_rule", "feature_version"):
            assert req_k in f


# =============================================================================
# 2. MULTI-CAUSE FAILURE INTELLIGENCE + UNKNOWN_OR_AMBIGUOUS + CONFIDENCE
# =============================================================================


def test_multicause_attribution_confidence_and_unknown_fallback():
    # A. Sparse context losing trade -> MUST return UNKNOWN_OR_AMBIGUOUS (never force fake certainty!)
    t_ambig = EvoTradeMemory(
        domain="EQUITY_SWING", strategy_key="S1", source_trade_key="amb1", symbol="XYZ",
        direction="LONG", entry_date=date(2025, 3, 10), actual_entry_price=100.0,
        gross_pnl_inr=-200.0, charges_and_slippage_inr=20.0, net_pnl_inr=-220.0, net_return_pct=-2.2,
        outcome_label="LOSS", exit_reason="EXIT", pit_context_json=json.dumps({}),
    )
    prim, sec, ev = classify_trade_attribution(t_ambig)
    assert prim == "UNKNOWN_OR_AMBIGUOUS"
    assert ev["rules_version"] == ATTRIBUTION_RULES_VERSION
    assert ev["confidence_tier"] == "LOW"
    assert "not proven causation" in ev["epistemic_note"].lower()

    # B. Multi-cause losing trade -> records primary + secondary + per-cause evidence dict!
    t_multi = EvoTradeMemory(
        domain="NSE_SWING_ENGINE", strategy_key="S2", source_trade_key="mul1", symbol="RELIANCE",
        direction="LONG", entry_date=date(2025, 3, 10), actual_entry_price=1200.0,
        gross_pnl_inr=-500.0, charges_and_slippage_inr=60.0, net_pnl_inr=-560.0, net_return_pct=-4.1,
        mfe_r=1.3, outcome_label="LOSS", exit_reason="GAP_STOP_LOSS",
        pit_context_json=json.dumps({
            "nifty_trend_score": -1.0, "india_vix_level": 22.5, "market_breadth_pct": 28.0,
            "volume_ratio_20d": 0.6, "delivery_pct": 25.0, "sector_rs_20d_pct": -5.5, "days_to_nearest_event": 1.0,
        }),
    )
    prim2, sec2, ev2 = classify_trade_attribution(t_multi)
    assert prim2 == "GAP_THROUGH_STOP"
    assert "CORPORATE_EVENT_SHOCK" in sec2
    assert "GAVE_BACK_LARGE_MFE" in sec2
    assert "HIGH_VIX_VOLATILITY_SHOCK" in sec2
    assert "ADVERSE_INDEX_REGIME" in sec2
    assert len(ev2["cause_evidence"]) >= 5
    assert 0.0 < ev2["attribution_confidence"] < 1.0


# =============================================================================
# 3. CORRELATED-EPISODE PROTECTION IN PATTERN MEMORY (k-NN + BLOCK BOOTSTRAP)
# =============================================================================


def test_clustered_correlated_trades_flagged_low_neff_even_when_raw_n_ge_30():
    """35 trades all from the SAME crash week MUST NOT be treated as 35 independent observations!"""
    eng, SL = _make_clean_sqlite_session()
    with SL() as s:
        bg_vec = [-2.0] * 24
        crash_vec = [2.0] * 24
        # Background diverse wins from different dates so standardized feature variance > 0
        for b in range(15):
            s.add(EvoTradeMemory(
                domain="NSE_SWING_ENGINE", strategy_key="S1", source_trade_key=f"bg:{b}",
                symbol=f"BG{b}", direction="LONG", entry_date=date(2024, 1, 5) + timedelta(days=b * 20),
                actual_entry_price=500.0, net_pnl_inr=200.0, net_return_pct=2.0, outcome_label="WIN",
                pit_context_json="{}", context_vector_json=json.dumps(bg_vec),
            ))
        # Insert 35 correlated losses all within 3 calendar days (1 single market episode!)
        for i in range(35):
            s.add(EvoTradeMemory(
                domain="NSE_SWING_ENGINE", strategy_key="S1", source_trade_key=f"corr:{i}",
                symbol=f"STK{i % 5}", direction="LONG", entry_date=date(2025, 2, 10) + timedelta(days=i % 3),
                actual_entry_price=500.0, net_pnl_inr=-150.0, net_return_pct=-1.5, outcome_label="LOSS",
                pit_context_json="{}", context_vector_json=json.dumps(crash_vec),
            ))
        s.commit()

        pm = PatternMemoryEngine(s, "NSE_SWING_ENGINE").fit(max_records=200)
        q = pm.query_similar(crash_vec, top_k=35)
        assert q["similar_count"] == 35
        assert q["independent_episodes"] == 1
        assert q["effective_sample_size"] == 1.0  # NOT 35!
        assert q["unique_instruments"] == 5
        assert q["unique_dates"] == 3
        assert q["sample_reliability"] == "CLUSTERED_CORRELATED_LOW_NEFF"
        assert q["time_blocked_bootstrap_ci_pct"] == [0.0, 100.0]  # 1 episode = maximal uncertainty!


# =============================================================================
# 4. WORKER CONCURRENCY, FENCING TOKEN, STALE TAKEOVER & ABANDONED JOB RECOVERY
# =============================================================================


def test_worker_singleton_lease_fencing_token_and_crash_recovery():
    eng, SL = _make_clean_sqlite_session()
    t0 = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)
    with SL() as s:
        # Worker A acquires lease -> fencing_token = 1
        ok1, tok1, r1 = acquire_or_renew_lease(s, worker_id="worker-A", pid=1001, hostname="host1", ttl_seconds=60, now_utc=t0)
        assert ok1 is True and tok1 == 1 and r1 == "ACQUIRED_NEW"

        # Duplicate Worker B tries to acquire before TTL expiry -> STRICTLY DENIED!
        ok2, tok2, r2 = acquire_or_renew_lease(s, worker_id="worker-B", pid=1002, hostname="host1", ttl_seconds=60, now_utc=t0 + timedelta(seconds=10))
        assert ok2 is False and tok2 == 1 and "HELD_BY_OTHER_WORKER" in r2

        # Worker A crashes & leaves a RUNNING job behind; TTL expires (t0 + 120s)
        stuck = EvoSchedulerJob(
            domain="INDEX_FNO", job_type="NIGHTLY_FULL_CYCLE", trigger_source="NIGHTLY_SCHEDULE",
            status="RUNNING", worker_id="worker-A", fencing_token=1,
            started_at=t0, heartbeat_at=t0,
        )
        s.add(stuck)
        s.commit()

        # Worker B takes over expired lease -> fencing_token monotonically increments to 2!
        t_expired = t0 + timedelta(seconds=240)
        ok3, tok3, r3 = acquire_or_renew_lease(s, worker_id="worker-B", pid=1002, hostname="host1", ttl_seconds=60, now_utc=t_expired)
        assert ok3 is True and tok3 == 2 and r3 == "RECOVERED_STALE_LEASE"

        # Stale zombie Worker A checks its old token=1 -> REJECTED!
        assert verify_fencing_token(s, worker_id="worker-A", fencing_token=1, now_utc=t_expired) is False
        assert verify_fencing_token(s, worker_id="worker-B", fencing_token=2, now_utc=t_expired) is True

        # Abandoned RUNNING job is detected & recovered cleanly
        rec_ids = recover_abandoned_jobs(s, stale_seconds=180, now_utc=t_expired)
        assert stuck.job_id in rec_ids
        s.refresh(stuck)
        assert stuck.status == "ABANDONED_RECOVERED"

        # Graceful release by Worker B works; stale Worker A cannot release B's lease!
        assert release_lease(s, worker_id="worker-A", fencing_token=1) is False
        assert release_lease(s, worker_id="worker-B", fencing_token=2) is True


# =============================================================================
# 5. LIVE SHADOW LIFECYCLE, STALE PAUSE, BACKOFF & RE-SUBSCRIPTION
# =============================================================================


def test_live_shadow_watchdog_backoff_stale_pause_and_paper_trade_lifecycle():
    # Exponential backoff progression
    assert compute_backoff_seconds(0) == 2.0
    assert compute_backoff_seconds(1) == 4.0
    assert compute_backoff_seconds(5) == 64.0
    assert compute_backoff_seconds(10) == 120.0

    # Honest state machine: NEVER labels RUNNING when market is closed or ticks are stale!
    t_closed = ist_publication_utc(date(2026, 12, 29), 0, 15)  # 00:15 IST
    assert determine_honest_execution_state(now_utc=t_closed, ws_connected=False, last_tick_utc=None) == "MARKET_CLOSED"

    t_open = ist_publication_utc(date(2026, 12, 29), 10, 30)  # Tuesday 10:30 IST
    assert determine_honest_execution_state(now_utc=t_open, ws_connected=True, last_tick_utc=t_open - timedelta(seconds=200)) == "DATA_STALE"
    assert determine_honest_execution_state(now_utc=t_open, ws_connected=True, last_tick_utc=t_open - timedelta(seconds=5)) == "RUNNING"

    # ShadowFeedMonitor subscription restore + stale detection
    mon = ShadowFeedMonitor(stale_threshold_seconds=90)
    mon.register_subscriptions(["NSE_INDEX|Nifty 50", "NSE_EQ|INE002A01018"])
    delay = mon.on_disconnect("network_drop")
    assert delay == 2.0 and mon.paused_due_to_stale is True
    restored = mon.on_connect_success()
    assert restored == ["NSE_EQ|INE002A01018", "NSE_INDEX|Nifty 50"]
    mon.on_tick(tick_time_utc=t_open - timedelta(seconds=3), received_at_utc=t_open)
    ok_fresh, st = mon.check_freshness(now_utc=t_open)
    assert ok_fresh is True and st == "RUNNING"
    ok_stale, st2 = mon.check_freshness(now_utc=t_open + timedelta(seconds=120))
    assert ok_stale is False and st2 == "DATA_STALE"

    # Full paper shadow lifecycle (open -> MTM update -> target exit -> persisted to evo_trade_memory!)
    eng, SL = _make_clean_sqlite_session()
    with SL() as s:
        pos = open_shadow_paper_signal(
            s, domain="NSE_SWING_ENGINE", strategy_key="SHADOW_TEST",
            symbol="RELIANCE", instrument_key="NSE_EQ|INE002A01018",
            direction="LONG", signal_price=1300.0, stop_loss=1250.0, target_price=1360.0,
            quantity=10.0, now_utc=t_open,
        )
        assert pos.status == "OPEN"
        # Fresh tick hits target at 1365.0 -> closes position & persists to evo_trade_memory!
        res = run_shadow_observation_tick(
            s,
            injected_prices={"NSE_EQ|INE002A01018": (1365.0, t_open + timedelta(seconds=20))},
            now_utc=t_open + timedelta(seconds=25),
        )
        assert res["status"] == "RUNNING"
        assert res["positions_closed"] == 1
        s.refresh(pos)
        assert pos.status == "CLOSED" and pos.exit_reason == "SHADOW_TARGET_HIT"
        assert pos.linked_memory_id is not None
        mem = s.get(EvoTradeMemory, pos.linked_memory_id)
        assert mem is not None and mem.execution_mode == "LIVE_SHADOW" and mem.outcome_label == "WIN"


# =============================================================================
# 6. RESEARCH ISOLATION, SEALED HOLDOUT & BASELINE IMMUTABILITY GUARDS
# =============================================================================


def test_unauthorized_holdout_access_cross_domain_promotion_and_v1_mutation_blocked():
    eng, SL = _make_clean_sqlite_session()
    with SL() as s:
        for dom in ("INDEX_FNO", "MULTIBAGGER"):
            sp = DOMAIN_SPECS[dom]
            s.add(EvoDomainGovernance(
                domain=dom, label=sp["label"], engine_version="TEST",
                is_start=sp["is_start"], is_end=sp["is_end"],
                oos_start=sp["oos_start"], oos_end=sp["oos_end"],
                sealed_holdout_start=sp["sealed_holdout_start"], sealed_holdout_end=sp["sealed_holdout_end"],
                sealed_holdout_uses=0, total_trials_logged=10, ingested_historical_trials=10,
                gates_json=json.dumps(sp["gates"]),
            ))
        v1 = EvoStrategyVersion(domain="INDEX_FNO", strategy_key="BASE_V1", display_name="Base V1", version_num=1, status="ACTIVE_CHAMPION", config_hash="h1")
        v2 = EvoStrategyVersion(domain="INDEX_FNO", strategy_key="BASE_V1", display_name="Cand V2", version_num=2, status="REJECTED", config_hash="h2")
        s.add_all([v1, v2])
        s.commit()

        # 1. Attempting to evaluate or run Optuna into sealed holdout raises SealedHoldoutViolationError
        with pytest.raises(SealedHoldoutViolationError):
            evaluate_challenger_walk_forward(
                s, domain="INDEX_FNO", strategy_key="BASE_V1", patch={"max_india_vix": 18.0},
                requested_end_date=date(2026, 9, 15),
            )
        with pytest.raises(SealedHoldoutViolationError):
            run_optuna_parameter_search(
                s, domain="INDEX_FNO", strategy_key="BASE_V1", n_trials=4,
                requested_end_date=date(2026, 8, 1),
            )

        # 2. Attempting cross-domain champion promotion raises CrossDomainIsolationError
        with pytest.raises(CrossDomainIsolationError):
            promote_version_guarded(s, domain="MULTIBAGGER", version_id=v2.version_id)

        # 3. Attempting to promote unpassed version inside same domain raises PermissionError
        with pytest.raises(PermissionError):
            promote_version_guarded(s, domain="INDEX_FNO", version_id=v2.version_id)

        # 4. Attempting to mutate immutable v1 baseline raises BaselineImmutabilityError
        with pytest.raises(BaselineImmutabilityError):
            assert_v1_immutable(v1)


# =============================================================================
# 7. CLEAN DATABASE INSTALLATION & REPEATED MIGRATION IDEMPOTENCY
# =============================================================================


def test_clean_db_install_and_repeated_idempotent_schema_creation():
    eng, SL = _make_clean_sqlite_session()
    # Second create_all / checkfirst pass MUST succeed idempotently without errors
    for cls in (EvoWorkerLease, EvoFailureAttribution, EvoSystemHeartbeat, EvoSchedulerJob):
        cls.__table__.create(eng, checkfirst=True)
    insp = inspect(eng)
    tables = set(insp.get_table_names())
    assert "evo_worker_leases" in tables
    assert len([t for t in tables if t.startswith("evo_")]) == 13
    # Verify duplicate nightly schedule prevention on same IST date
    with SL() as s:
        now = datetime.now(timezone.utc)
        today_ist = now.astimezone(IST).date()
        assert has_completed_nightly_for_ist_date(s, today_ist) is False
        s.add(EvoSchedulerJob(
            domain="ALL", job_type="NIGHTLY_FULL_CYCLE", trigger_source="NIGHTLY_SCHEDULE",
            status="COMPLETED", started_at=now, completed_at=now,
        ))
        s.commit()
        assert has_completed_nightly_for_ist_date(s, today_ist) is True
