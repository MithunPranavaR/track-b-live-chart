"""24/7 Operations & Research Monitor + Entry/Exit Holdout Decontamination Verification Suite."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.storage.database import SessionLocal
from app.strategy_evolution.memory_rebuilder import audit_every_stored_row_pit_integrity
from app.strategy_evolution.models import (
    EvoDomainGovernance,
    EvoExperiment,
    EvoFailureAttribution,
    EvoHypothesis,
    EvoIngestionReconciliation,
    EvoOpsEvent,
    EvoOpsReport,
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
from app.strategy_evolution.ops_monitor import (
    check_live_holdout_and_pit_integrity,
    collect_ops_monitor_snapshot,
    detect_and_log_heartbeat_gap,
    generate_ops_report,
    log_ops_event,
)
from app.strategy_evolution.spec import DOMAIN_SPECS, PIT_FEATURE_VERSION, VALID_DOMAINS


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
        EvoOpsEvent,
        EvoOpsReport,
    ):
        cls.__table__.create(eng, checkfirst=True)
    return eng, sessionmaker(bind=eng)


def _seed_govs(s):
    for dom, sp in DOMAIN_SPECS.items():
        s.add(
            EvoDomainGovernance(
                domain=dom,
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


def test_all_4_domains_strictly_disjoint_is_oos_holdout_windows():
    """Verify IS < OOS < Sealed Holdout strict non-overlapping ordering on all 4 domains (incl. MULTIBAGGER)."""
    for dom in VALID_DOMAINS:
        sp = DOMAIN_SPECS[dom]
        assert sp["is_start"] <= sp["is_end"] < sp["oos_start"] <= sp["oos_end"] < sp["sealed_holdout_start"] <= sp["sealed_holdout_end"], (
            f"Overlapping window detected in DOMAIN_SPECS[{dom}]: {sp}"
        )


def test_boundary_straddling_exit_date_caught_by_pit_and_integrity_audit():
    """A trade entered BEFORE sealed_holdout_start (2026-06-15) but exited INSIDE holdout (2026-07-10)
    MUST be caught by BOTH `audit_every_stored_row_pit_integrity` and `check_live_holdout_and_pit_integrity`."""
    _eng, SL = _make_clean_sqlite()
    with SL() as s:
        _seed_govs(s)
        s.add(
            EvoTradeMemory(
                domain="EQUITY_SWING",
                strategy_key="TEST_STRAT",
                source_trade_key="boundary-leak-1",
                symbol="RELIANCE",
                direction="LONG",
                entry_date=date(2026, 6, 15),
                exit_date=date(2026, 7, 10),
                actual_entry_price=1200.0,
                actual_exit_price=1260.0,
                quantity=10.0,
                net_pnl_inr=500.0,
                net_return_pct=4.17,
                outcome_label="WIN",
                pit_context_json=json.dumps({
                    "feature_version": PIT_FEATURE_VERSION,
                    "decision_timestamp_utc": "2026-06-15T03:45:00+00:00",
                    "_pit_avail_ts": {"entry_hour_ist": "2026-06-15T03:45:00+00:00"},
                }),
                context_vector_json="[]",
            )
        )
        s.commit()

        pit_audit = audit_every_stored_row_pit_integrity(s)
        assert pit_audit["total_holdout_violations"] == 1
        assert pit_audit["zero_leaks_verified"] is False

        integ = check_live_holdout_and_pit_integrity(s, log_on_violation=True)
        assert integ["integrity_clean"] is False
        assert integ["trade_entry_in_holdout"] == 0
        assert integ["trade_exit_in_holdout"] == 1
        assert integ["total_violations"] >= 1
        crit_ev = s.scalar(select(EvoOpsEvent).where(EvoOpsEvent.event_type == "INTEGRITY_VIOLATION"))
        assert crit_ev is not None and crit_ev.severity == "CRITICAL"


def test_ops_monitor_10_metrics_heartbeat_gap_and_daily_weekly_reports():
    """Verify all 10 Operations Monitor dimensions, heartbeat-gap logging, and idempotent Daily/Weekly reports."""
    _eng, SL = _make_clean_sqlite()
    now = datetime(2026, 12, 29, 11, 0, 0, tzinfo=timezone.utc)  # 16:30 IST
    with SL() as s:
        _seed_govs(s)

        # Simulate active worker lease + heartbeat + prior 300s heartbeat gap
        s.add(
            EvoWorkerLease(
                lease_key="evolution_daemon",
                worker_id="evo-worker@test:101",
                pid=101,
                hostname="test-host",
                software_version="TEST",
                fencing_token=3,
                status="ACTIVE",
                acquired_at=now - timedelta(hours=4),
                last_renewed_at=now - timedelta(seconds=10),
                lease_expires_at=now + timedelta(seconds=80),
            )
        )
        s.add(
            EvoSystemHeartbeat(
                component="evolution_worker",
                status="MARKET_CLOSED",
                execution_state="MARKET_CLOSED",
                worker_id="evo-worker@test:101",
                pid=101,
                hostname="test-host",
                fencing_token=3,
                uptime_started_at=now - timedelta(hours=4),
                last_heartbeat_at=now - timedelta(seconds=10),
                ws_connection_state="MARKET_CLOSED",
            )
        )
        s.add(
            EvoSystemHeartbeat(
                component="upstox_ws_shadow",
                status="MARKET_CLOSED",
                execution_state="MARKET_CLOSED",
                ws_connection_state="CONNECTED",
                last_received_tick_utc=now - timedelta(minutes=70),
                last_market_data_utc=now - timedelta(minutes=70),
                uptime_started_at=now - timedelta(hours=4),
                last_heartbeat_at=now - timedelta(seconds=10),
            )
        )
        # Seed ops events (startup, WS duration, genuine ticks, disconnect)
        log_ops_event(s, event_type="WORKER_STARTUP", message="boot", event_time_utc=now - timedelta(hours=4), commit=False)
        log_ops_event(s, event_type="WS_SESSION_DURATION", duration_seconds=180.0, message="ws ok", event_time_utc=now - timedelta(hours=2), commit=False)
        log_ops_event(s, event_type="GENUINE_TICK_RECEIVED", numeric_value=15.0, message="ticks", event_time_utc=now - timedelta(hours=2), commit=False)
        log_ops_event(s, event_type="WS_DISCONNECTED", severity="WARN", message="brief drop", event_time_utc=now - timedelta(hours=1), commit=False)

        # Seed shadow paper positions (1 OPEN + 1 CLOSED) and scheduler jobs
        s.add(
            EvoShadowPosition(
                domain="INDEX_FNO",
                strategy_key="strat_india_orb_pdh_pdl",
                symbol="NIFTY 50",
                instrument_key="NSE_INDEX|Nifty 50",
                direction="LONG",
                status="OPEN",
                signal_time_utc=now - timedelta(hours=3),
                signal_price=24500.0,
                simulated_fill_price=24502.0,
                latest_ltp=24520.0,
                quantity=25.0,
            )
        )
        s.add(
            EvoShadowPosition(
                domain="INDEX_FNO",
                strategy_key="strat_india_orb_pdh_pdl",
                symbol="NIFTY 50",
                instrument_key="NSE_INDEX|Nifty 50",
                direction="LONG",
                status="CLOSED",
                signal_time_utc=now - timedelta(hours=5),
                closed_at=now - timedelta(hours=2),
                signal_price=24400.0,
                simulated_fill_price=24401.0,
                latest_ltp=24450.0,
                exit_price=24450.0,
                quantity=25.0,
                unrealized_or_net_pnl_inr=1175.0,
                net_return_pct=0.19,
            )
        )
        s.add(
            EvoSchedulerJob(
                domain="ALL",
                job_type="NIGHTLY_FULL_CYCLE",
                trigger_source="NIGHTLY_SCHEDULE",
                status="ABANDONED_RECOVERED",
                completed_at=now - timedelta(hours=6),
            )
        )
        s.add(
            EvoSchedulerJob(
                domain="INDEX_FNO",
                job_type="CHALLENGER_CYCLE",
                trigger_source="ON_DEMAND",
                status="DEAD_LETTER",
                completed_at=now - timedelta(hours=3),
            )
        )
        s.commit()

        gap_logged = detect_and_log_heartbeat_gap(
            s,
            previous_heartbeat_utc=now - timedelta(seconds=300),
            now_utc=now,
            gap_threshold_seconds=180.0,
            worker_id="evo-worker@test:101",
            fencing_token=3,
        )
        assert gap_logged == 300.0

        snap = collect_ops_monitor_snapshot(s, now_utc=now)
        m = snap["metrics"]
        assert m["1_worker_uptime_and_restarts"]["worker_alive"] is True
        assert m["1_worker_uptime_and_restarts"]["restart_count_24h"] == 1
        assert m["1_worker_uptime_and_restarts"]["heartbeat_gaps_24h"] == 1
        assert m["4_last_genuine_market_tick"]["genuine_ticks_24h"] == 15
        assert m["5_websocket_connection_duration"]["connected_seconds_24h"] == 180.0
        assert m["5_websocket_connection_duration"]["disconnect_count_24h"] == 1
        assert m["7_paper_trades_created_and_completed"]["created_total"] == 2
        assert m["7_paper_trades_created_and_completed"]["open_now"] == 1
        assert m["7_paper_trades_created_and_completed"]["completed_total"] == 1
        assert m["7_paper_trades_created_and_completed"]["realized_net_pnl_inr"] == 1175.0
        assert m["7_paper_trades_created_and_completed"]["live_broker_order_routes"] == 0
        assert m["8_database_health"]["healthy"] is True
        assert m["9_stale_jobs_and_recovery_events"]["abandoned_recovered_total"] == 1
        assert m["9_stale_jobs_and_recovery_events"]["dead_letter_total"] == 1
        assert m["10_holdout_and_pit_integrity"]["integrity_clean"] is True
        assert snap["certification_progress"]["certified_24x7"] is False  # 4h < 72h and no reboot proof

        # Daily & Weekly report generation + idempotency
        d1 = generate_ops_report(s, report_kind="DAILY", now_utc=now, write_artifacts=False)
        assert d1["status"] == "GENERATED" and d1["period_key"] == "2026-12-29"
        assert "Daily Research & Operations Report" in d1["markdown_body"]
        d2 = generate_ops_report(s, report_kind="DAILY", now_utc=now, write_artifacts=False)
        assert d2["status"] == "ALREADY_EXISTS"

        w1 = generate_ops_report(s, report_kind="WEEKLY", now_utc=now, write_artifacts=False)
        assert w1["status"] == "GENERATED" and w1["period_key"] == "2026-W53"
        assert "Weekly Strategy-Evolution & Operations Report" in w1["markdown_body"]


def test_live_postgres_ops_monitor_clean_integrity_and_zero_boundary_leaks():
    """Live PostgreSQL proof: 0 entry leaks, 0 exit leaks, 0 skip leaks, 0 IS/OOS overlaps, 0 holdout uses."""
    with SessionLocal() as s:
        snap = collect_ops_monitor_snapshot(s)
        integ = snap["metrics"]["10_holdout_and_pit_integrity"]
        cov = snap["metrics"]["3_source_data_ingestion_coverage"]
        assert integ["integrity_clean"] is True, f"Integrity violations on live DB: {integ}"
        assert integ["total_violations"] == 0
        assert integ["trade_entry_in_holdout"] == 0
        assert integ["trade_exit_in_holdout"] == 0
        assert integ["skip_in_holdout"] == 0
        assert integ["boundary_overlap_errors"] == 0
        assert integ["domain_sealed_holdout_uses_total"] == 0
        assert integ["rf_global_ledger_holdout_uses"] == 0
        assert cov["all_sources_exact"] is True
        assert cov["pending_eligible_total"] == 0
        assert snap["live_broker_order_routes"] == 0


def test_bootstrap_guard_never_reinjects_duplicates_or_holdout_after_reconciliation():
    """Regression Proof: Once domains are reconciled at 100%-eligible (`complete_100pct*`),
    calling `bootstrap_historical_memory` MUST be a safe zero-row no-op and NEVER re-inject
    duplicates or holdout rows during nightly cycles."""
    from app.strategy_evolution.context_enricher import bootstrap_historical_memory

    with SessionLocal() as s:
        res = bootstrap_historical_memory(s)
        for dom in VALID_DOMAINS:
            assert res[dom]["status"] == "ALREADY_RECONCILED_100PCT_CLEAN"
            assert res[dom]["trades_added"] == 0
            assert res[dom]["skips_added"] == 0
        integ = check_live_holdout_and_pit_integrity(s, log_on_violation=False)
        assert integ["integrity_clean"] is True
        assert integ["total_violations"] == 0
