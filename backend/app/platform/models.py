"""Phase 6 SQLAlchemy ORM Models (Migration v10 — `010_phase6_platform_tables`).

Covers:
1. Unified End-to-End Daily Run Orchestration & Per-Partition Checkpoints / Dead-Letter Queue
2. Immutable RBAC Audit Log & Configuration Change-Control Proposals
3. Point-in-Time Historical Backtesting, Walk-Forward Experiments, Immutable Trade Ledger & Equity Curve
4. Operational System Alerts
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.storage.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return uuid4().hex


class PlatformDailyRun(Base):
    """Master durable E2E daily run orchestrating Phases 1 -> 2 -> 3 -> 4 -> 5."""

    __tablename__ = "platform_daily_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True, index=True)
    market: Mapped[str] = mapped_column(String(32), nullable=False, default="NSE_CASH")
    session_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    run_purpose: Mapped[str] = mapped_column(String(32), nullable=False, default="EOD_DAILY")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="SCHEDULED", index=True)
    data_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="FIXTURE_OR_ARCHIVE")

    universe_snapshot_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    phase2_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phase3_provisional_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phase3_final_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phase4_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phase5_plan_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    expected_unique_securities: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    terminal_security_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    terminal_coverage_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    data_complete_security_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    data_completeness_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    candidate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    watchlist_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    no_setup_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    blocked_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    data_incomplete_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    source_wait_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    processing_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    phase_watermarks_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    source_finality_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    config_manifest_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    config_manifest_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    app_build_id: Mapped[str] = mapped_column(String(64), nullable=False, default="v1.0.0-phase6")
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    warnings_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    alerts_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    is_latest_for_session: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    superseded_by_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_platform_daily_runs_session_latest", "session_date", "is_latest_for_session"),
    )


class PlatformDailyRunPartition(Base):
    """Durable partition/checkpoint & dead-letter queue for bounded retryable execution."""

    __tablename__ = "platform_daily_run_partitions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    daily_run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("platform_daily_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    phase_name: Mapped[str] = mapped_column(String(32), nullable=False)
    partition_key: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING", index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    payload_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        UniqueConstraint("daily_run_id", "phase_name", "partition_key", name="uq_platform_partition_run_key"),
    )


class PlatformAuditEvent(Base):
    """Immutable, secret-redacted audit ledger for all RBAC-protected mutations."""

    __tablename__ = "platform_audit_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="SUCCESS")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, index=True)


class PlatformConfigProposal(Base):
    """Change-control ledger for staged configuration proposals & authorized promotions."""

    __tablename__ = "platform_config_proposals"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    config_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    current_version: Mapped[str] = mapped_column(String(32), nullable=False)
    proposed_version: Mapped[str] = mapped_column(String(32), nullable=False)
    current_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    proposed_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    diff_summary: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_by: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PROPOSED", index=True)
    validation_report_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    promoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class PlatformBacktestExperiment(Base):
    """Immutable historical point-in-time backtest & walk-forward experiment record."""

    __tablename__ = "platform_backtest_experiments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    experiment_name: Mapped[str] = mapped_column(String(160), nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False, default="NSE_SWING_BREAKOUT_LONG_V1")
    strategy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    config_manifest_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    fill_fidelity_level: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    cost_schedule_version: Mapped[str] = mapped_column(String(64), nullable=False)
    cost_model_label: Mapped[str] = mapped_column(String(40), nullable=False)
    point_in_time_universe_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    point_in_time_events_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    embargo_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="QUEUED", index=True)

    assumptions_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    splits_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    metrics_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    walk_forward_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    holdout_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    sensitivity_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    benchmark_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    selection_quality_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    robustness_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    warnings_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    created_by: Mapped[str] = mapped_column(String(128), nullable=False, default="SYSTEM")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PlatformBacktestTrade(Base):
    """Immutable per-trade historical record belonging to a PlatformBacktestExperiment."""

    __tablename__ = "platform_backtest_trades"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    experiment_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("platform_backtest_experiments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    fold_label: Mapped[str] = mapped_column(String(48), nullable=False, default="FULL")
    split_type: Mapped[str] = mapped_column(String(24), nullable=False, default="OUT_OF_SAMPLE")
    security_id: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    sector_group: Mapped[str] = mapped_column(String(64), nullable=False, default="UNCLASSIFIED")
    index_memberships_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    market_regime: Mapped[str] = mapped_column(String(32), nullable=False, default="RISK_ON")
    score_100: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)

    entry_session: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    exit_session: Mapped[date] = mapped_column(Date, nullable=False)
    holding_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    fill_fidelity_level: Mapped[str] = mapped_column(String(40), nullable=False)

    entry_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    stop_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    target_1: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    target_2: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    exit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    exit_reason: Mapped[str] = mapped_column(String(48), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)

    gross_pnl_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    entry_slippage_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    exit_slippage_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    brokerage_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    statutory_charges_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    total_costs_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"))
    net_pnl_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    realized_r_gross: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False, default=Decimal("0.0000"))
    realized_r_net: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False, default=Decimal("0.0000"))

    gap_through_stop: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ohlc_ambiguity_stop_first: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cost_schedule_version: Mapped[str] = mapped_column(String(64), nullable=False)


class PlatformBacktestEquityPoint(Base):
    """Daily equity, cash, drawdown & benchmark series for a PlatformBacktestExperiment."""

    __tablename__ = "platform_backtest_equity_points"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    experiment_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("platform_backtest_experiments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    equity_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    cash_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    deployed_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    drawdown_pct: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False, default=Decimal("0.0000"))
    open_positions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    benchmark_equity_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    benchmark_return_pct: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False, default=Decimal("0.0000"))

    __table_args__ = (
        UniqueConstraint("experiment_id", "session_date", name="uq_platform_bt_equity_exp_day"),
    )


class PlatformSystemAlert(Base):
    """Operational alert log (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`) per Phase 6 Section 8."""

    __tablename__ = "platform_system_alerts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    alert_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    affected_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    operator_action: Mapped[str] = mapped_column(Text, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
