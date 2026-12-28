"""Phase 2 End-to-End Verification Suite — All 4 Domains, 100% Row-Level PIT-v2 Audit,
Reconciliation Accounting, Deliberate Stale-Worker Write Rejection & Dead-Letter Queue.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.storage.database import SessionLocal
from app.strategy_evolution.live_shadow import run_nightly_evolution_cycle
from app.strategy_evolution.memory_rebuilder import (
    _upsert_reconciliation,
    audit_every_skip_row_pit_integrity,
    audit_every_stored_row_pit_integrity,
)
from app.strategy_evolution.models import (
    EvoDomainGovernance,
    EvoExperiment,
    EvoFailureAttribution,
    EvoHypothesis,
    EvoIngestionReconciliation,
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
from app.strategy_evolution.spec import DOMAIN_SPECS, PIT_FEATURE_VERSION, VALID_DOMAINS
from app.strategy_evolution.worker_lease import (
    acquire_or_renew_lease,
    record_job_failure_or_dead_letter,
)


def _make_clean_sqlite():
    eng = create_engine("sqlite:///:memory:")
    for cls in (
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
        EvoIngestionReconciliation,
    ):
        cls.__table__.create(eng, checkfirst=True)
    return eng, sessionmaker(bind=eng)


def test_stale_worker_paused_then_attempts_write_strictly_rejected():
    """Priority 4 Proof: Pause Worker A -> lease expires -> Worker B acquires token 2 ->
    Worker A wakes up and attempts a nightly cycle write with stale token 1 -> MUST BE REJECTED!"""
    eng, SL = _make_clean_sqlite()
    t_now = datetime.now(timezone.utc)
    t0 = t_now - timedelta(seconds=120)
    with SL() as s:
        sp = DOMAIN_SPECS["INDEX_FNO"]
        s.add(
            EvoDomainGovernance(
                domain="INDEX_FNO",
                label=sp["label"],
                engine_version="TEST",
                is_start=sp["is_start"],
                is_end=sp["is_end"],
                oos_start=sp["oos_start"],
                oos_end=sp["oos_end"],
                sealed_holdout_start=sp["sealed_holdout_start"],
                sealed_holdout_end=sp["sealed_holdout_end"],
                sealed_holdout_uses=0,
                total_trials_logged=10,
                ingested_historical_trials=10,
                gates_json=json.dumps(sp["gates"]),
            )
        )
        s.commit()

        # 1. Worker A acquires lease (token = 1)
        ok_a, tok_a, _ = acquire_or_renew_lease(s, worker_id="worker-A", pid=111, hostname="h1", ttl_seconds=30, now_utc=t0)
        assert ok_a is True and tok_a == 1

        # 2. Worker A is paused / stalls; lease expires; Worker B takes over (token = 2)
        t_later = datetime.now(timezone.utc)
        ok_b, tok_b, r_b = acquire_or_renew_lease(s, worker_id="worker-B", pid=222, hostname="h1", ttl_seconds=120, now_utc=t_later)
        assert ok_b is True and tok_b == 2 and r_b == "RECOVERED_STALE_LEASE"

        # 3. Worker A wakes up and attempts to execute & persist a nightly cycle with stale token=1
        res = run_nightly_evolution_cycle(
            s,
            domains=["INDEX_FNO"],
            trigger_source="ON_DEMAND",
            worker_id="worker-A",
            pid=111,
            hostname="h1",
            fencing_token=tok_a,
        )
        assert res["status"] == "ABORTED_STALE_FENCING_TOKEN"
        # Confirm ZERO scheduler jobs were created by stale Worker A!
        jobs_cnt = int(s.scalar(select(func.count()).select_from(EvoSchedulerJob)) or 0)
        assert jobs_cnt == 0


def test_dead_letter_queue_after_repeated_job_failures():
    """Priority 4 Proof: Job failing max_retries=3 times transitions to DEAD_LETTER cleanly."""
    eng, SL = _make_clean_sqlite()
    with SL() as s:
        job = EvoSchedulerJob(
            domain="INDEX_FNO",
            job_type="NIGHTLY_FULL_CYCLE",
            trigger_source="ON_DEMAND",
            status="RUNNING",
            max_retries=3,
        )
        s.add(job)
        s.commit()

        assert record_job_failure_or_dead_letter(s, job, error_message="Transient DB timeout #1") == "FAILED"
        assert job.retry_count == 1
        assert record_job_failure_or_dead_letter(s, job, error_message="Transient DB timeout #2") == "FAILED"
        assert job.retry_count == 2
        assert record_job_failure_or_dead_letter(s, job, error_message="Persistent failure #3") == "DEAD_LETTER"
        assert job.retry_count == 3
        assert job.dead_letter_reason is not None and "max_retries=3" in job.dead_letter_reason


def test_reconciliation_conservation_rejects_arithmetic_gap_and_skip_audit_catches_holdout_leak():
    """Phase 2.1 Unit Proof:
    1. `_upsert_reconciliation` raises ValueError immediately if raw != dup + ing + excl + pend.
    2. `audit_every_skip_row_pit_integrity` catches any skip row inside sealed holdout (`session_date >= sealed_holdout_start`).
    """
    eng, SL = _make_clean_sqlite()
    with SL() as s:
        with pytest.raises(ValueError, match="RECONCILIATION ARITHMETIC MISMATCH"):
            _upsert_reconciliation(
                s,
                domain="INDEX_FNO",
                source_name="unit_gap_test",
                record_kind="SKIPS",
                source_row_count=100,
                duplicate_count=20,
                ingested_count=50,
                explicitly_excluded_count=10,
                pending_count=0,  # 20 + 50 + 10 + 0 = 80 != 100
                missing_data_count=0,
                pit_leak_violations_count=0,
                earliest_ts=None,
                latest_ts=None,
                checkpoint_cursor="test",
                source_provenance="test",
            )

        # Plant 1 valid pre-holdout skip + 1 holdout-leaking skip in INDEX_FNO (holdout starts 2026-07-01)
        s.add(
            EvoSignalSkipMemory(
                domain="INDEX_FNO",
                strategy_key="TEST_STRAT",
                source_skip_key="clean-1",
                symbol="NIFTY 50",
                session_date=date(2026, 6, 30),
                direction="LONG",
                skip_reason="OK_PRE_HOLDOUT",
            )
        )
        s.add(
            EvoSignalSkipMemory(
                domain="INDEX_FNO",
                strategy_key="TEST_STRAT",
                source_skip_key="leak-1",
                symbol="NIFTY 50",
                session_date=date(2026, 7, 1),
                direction="LONG",
                skip_reason="LEAK_IN_HOLDOUT",
            )
        )
        s.commit()

        sk_audit = audit_every_skip_row_pit_integrity(s)
        assert sk_audit["total_skip_rows_audited"] == 2
        assert sk_audit["total_skip_leak_violations"] == 1
        assert sk_audit["zero_skip_leaks_verified"] is False
        assert sk_audit["leak_samples"][0]["reason"] == "SKIP_IN_SEALED_HOLDOUT_OR_FORWARD_WINDOW"


def test_live_all_4_domains_pit_v2_zero_leaks_and_complete_reconciliation():
    """End-to-End Live PostgreSQL Proof across ALL 4 domains (Phase 2.1):
    - 100% of stored `evo_trade_memory` rows carry PIT_VEC_V2.0_STRICT_TS with ZERO timestamp & ZERO holdout leaks!
    - 100% of stored `evo_signal_skips_memory` rows pass PIT & sealed-holdout audit with ZERO leaks!
    - 100% of eligible pre-holdout rows ingested (`pending_count == 0`) across all 4 domains.
    - Exact mathematical conservation `raw == dup + ing + excl + pend` holds on EVERY reconciliation source.
    - All 4 domains have `sealed_holdout_uses == 0`.
    """
    with SessionLocal() as s:
        trade_audit = audit_every_stored_row_pit_integrity(s)
        assert trade_audit["total_rows_audited"] > 50_000, (
            f"Expected 100%-eligible rebuilt trade memory (>50,000 rows), got {trade_audit['total_rows_audited']}"
        )
        assert trade_audit["zero_leaks_verified"] is True, f"Trade PIT leak detected: {trade_audit['leak_samples']}"
        assert trade_audit["total_leak_violations"] == 0
        assert trade_audit["total_holdout_violations"] == 0
        assert trade_audit["total_pit_v2_rows"] == trade_audit["total_rows_audited"]

        skip_audit = audit_every_skip_row_pit_integrity(s)
        assert skip_audit["total_skip_rows_audited"] > 50_000, (
            f"Expected 100%-eligible rebuilt skip memory (>50,000 rows), got {skip_audit['total_skip_rows_audited']}"
        )
        assert skip_audit["zero_skip_leaks_verified"] is True, f"Skip PIT leak detected: {skip_audit['leak_samples']}"
        assert skip_audit["total_skip_leak_violations"] == 0

        # Verify all 4 isolated domains present + sealed holdouts untouched!
        for dom in VALID_DOMAINS:
            gov = s.get(EvoDomainGovernance, dom)
            assert gov is not None
            assert gov.sealed_holdout_uses == 0, f"Sealed holdout violated on {dom}!"
            assert dom in trade_audit["per_domain"]
            assert trade_audit["per_domain"][dom]["rows_checked"] > 0

        # Verify Multibagger includes BOTH winners AND losers (not just top-12 sample winners!)
        mb_losses = int(
            s.scalar(
                select(func.count())
                .select_from(EvoTradeMemory)
                .where(EvoTradeMemory.domain == "MULTIBAGGER", EvoTradeMemory.outcome_label == "LOSS")
            ) or 0
        )
        assert mb_losses > 0, "Expected losing Multibagger trades from full quarterly WF ledger!"

        # Verify reconciliation table populated for all 4 domains with EXACT conservation & 0 pending & 0 PIT leaks
        recons = list(s.scalars(select(EvoIngestionReconciliation)).all())
        assert len(recons) >= 9
        assert {r.domain for r in recons} == set(VALID_DOMAINS)
        by_src = {(r.domain, r.source_name, r.record_kind): r for r in recons}

        # Verify separate exact reconciliation rows exist for option trades & option skips (no 7,235-row gap!)
        assert ("INDEX_FNO", "option_backtest_trades", "TRADES") in by_src
        assert ("INDEX_FNO", "backtest_candidate_diagnostics", "SKIPS") in by_src
        assert ("INDEX_FNO", "option_backtest_runs.skipped_signals_json", "SKIPS") in by_src

        for r in recons:
            lhs = int(r.source_row_count)
            rhs = (
                int(r.duplicate_count)
                + int(r.ingested_count)
                + int(r.explicitly_excluded_count)
                + int(r.pending_count)
            )
            assert lhs == rhs, (
                f"Conservation failed on {r.domain}/{r.source_name}/{r.record_kind}: "
                f"{lhs} != {r.duplicate_count}+{r.ingested_count}+{r.explicitly_excluded_count}+{r.pending_count}"
            )
            assert r.pending_count == 0, f"Expected 0 pending rows on {r.domain}/{r.source_name}, got {r.pending_count}"
            assert r.pit_leak_violations_count == 0, f"PIT violations on {r.domain}/{r.source_name}: {r.pit_leak_violations_count}"
