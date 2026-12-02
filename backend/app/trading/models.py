"""Dedicated SQLAlchemy ORM Models for Phase 5 Trade Planning & Paper-Trading Engine (Migration v9).

All 12 tables are strictly additive and preserve Track B and Phases 1–4 tables untouched.
ALL currency, price, tick, risk, fee, slippage, and P&L columns use Numeric/Decimal (NEVER binary float!).
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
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


# =============================================================================
# 1. Conditional Trade Plans & Gate Ledger (Section 13.1 & 13.2)
# =============================================================================


class TradingPlanSnapshot(Base):
    __tablename__ = "trading_plan_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "security_id",
            "session_date",
            "strategy_id",
            "strategy_version",
            "input_snapshot_hash",
            name="uq_p5_plan_idempotent",
        ),
        Index("ix_p5_plan_sess_status", "session_date", "plan_status"),
        Index("ix_p5_plan_sec_sess", "security_id", "session_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    company_name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    index_memberships_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    sector_group: Mapped[str] = mapped_column(String(128), default="UNCLASSIFIED", nullable=False)
    source_scan_session: Mapped[date] = mapped_column(Date, nullable=False)  # Prior EOD Phase 3/4 session
    session_date: Mapped[date] = mapped_column(Date, nullable=False)  # Planned next trading session
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    input_snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    phase3_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phase3_screen_snapshot_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phase4_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phase4_research_snapshot_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phase3_score: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    phase3_rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    phase3_state: Mapped[str] = mapped_column(String(40), nullable=False)
    phase4_clearance: Mapped[str] = mapped_column(String(40), nullable=False)
    breakout_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    breakout_level: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    prior_close: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    tick_size: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("0.05"), nullable=False)
    breakout_level_source: Mapped[str] = mapped_column(String(64), default="PHASE2_DAILY_BREAKOUT", nullable=False)
    breakout_source_watermark: Mapped[str | None] = mapped_column(String(64), nullable=True)
    overhead_reference_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    median_20d_daily_volume: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    plan_status: Mapped[str] = mapped_column(String(40), nullable=False)
    primary_reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason_codes_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    explanation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Indicative / confirmed numeric preview fields (Decimal exact)
    entry_trigger_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    planned_entry_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    planned_stop_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    stop_driver: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stop_distance_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    planned_target_1: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    planned_target_2: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    realistic_net_r: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    planned_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    planned_risk_inr: Mapped[Decimal | None] = mapped_column(Numeric(16, 2), nullable=True)
    planned_capital_inr: Mapped[Decimal | None] = mapped_column(Numeric(16, 2), nullable=True)
    estimated_round_trip_cost_inr: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    trigger_consumed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    superseded_by_plan_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    plan_expiry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    model_versions_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    data_quality_status: Mapped[str] = mapped_column(String(32), default="COMPLETE", nullable=False)
    snapshot_payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    version_lock: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class TradingPlanGateResult(Base):
    __tablename__ = "trading_plan_gate_results"
    __table_args__ = (Index("ix_p5_gate_plan", "plan_id", "gate_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[str] = mapped_column(String(64), ForeignKey("trading_plan_snapshots.id", ondelete="CASCADE"), nullable=False)
    gate_code: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # PASS | INFO | WARN | FAIL | BLOCK | UNKNOWN
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    measured_value_json: Mapped[str] = mapped_column(Text, default="null", nullable=False)
    expected_threshold_json: Mapped[str] = mapped_column(Text, default="null", nullable=False)
    unit: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), default="phase5_engine", nullable=False)
    rule_version: Mapped[str] = mapped_column(String(32), default="5.0.0", nullable=False)
    explanation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# =============================================================================
# 2. Opening Ranges & Trigger Evaluations (Section 13.3 & 13.4)
# =============================================================================


class TradingOpeningRange(Base):
    __tablename__ = "trading_opening_ranges"
    __table_args__ = (
        UniqueConstraint("plan_id", name="uq_p5_orb_plan"),
        Index("ix_p5_orb_sec_sess", "security_id", "session_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    plan_id: Mapped[str] = mapped_column(String(64), ForeignKey("trading_plan_snapshots.id", ondelete="CASCADE"), nullable=False)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    window_start_ist: Mapped[str] = mapped_column(String(16), default="09:15", nullable=False)
    window_end_ist: Mapped[str] = mapped_column(String(16), default="09:30", nullable=False)
    orh: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    orl: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    total_volume: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    bar_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), default="15M_BAR", nullable=False)
    completeness_status: Mapped[str] = mapped_column(String(32), nullable=False)  # COMPLETE | INCOMPLETE | INVALID_SEQUENCE
    tick_size: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("0.05"), nullable=False)
    constituent_bar_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class TradingTriggerEvaluation(Base):
    __tablename__ = "trading_trigger_evaluations"
    __table_args__ = (
        UniqueConstraint("plan_id", "observation_id", "evaluator_version", name="uq_p5_trig_eval_idem"),
        Index("ix_p5_trig_plan_ts", "plan_id", "observation_timestamp"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    plan_id: Mapped[str] = mapped_column(String(64), ForeignKey("trading_plan_snapshots.id", ondelete="CASCADE"), nullable=False)
    observation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    observation_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    entry_trigger: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    trigger_bar_close: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    executable_reference_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    session_vwap: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    vwap_provenance: Mapped[str] = mapped_column(String(48), default="VWAP_UNKNOWN", nullable=False)
    stod_rvol: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    stod_baseline_median_vol: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    stod_sample_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    gap_from_prev_close_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    pct_above_breakout: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    trigger_outcome: Mapped[str] = mapped_column(String(40), nullable=False)
    reason_codes_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    gate_results_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    evaluator_version: Mapped[str] = mapped_column(String(32), default="5.0.0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# =============================================================================
# 3. Paper Positions, Append-Only Fills & Exits (Section 13.5, 13.6, 13.7)
# =============================================================================


class TradingPaperPosition(Base):
    __tablename__ = "trading_paper_positions"
    __table_args__ = (
        UniqueConstraint("source_plan_id", name="uq_p5_pos_source_plan"),
        Index("ix_p5_pos_status_sec", "status", "security_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    source_plan_id: Mapped[str] = mapped_column(String(64), ForeignKey("trading_plan_snapshots.id"), nullable=False)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    sector_group: Mapped[str] = mapped_column(String(128), default="UNCLASSIFIED", nullable=False)
    entry_session: Mapped[date] = mapped_column(Date, nullable=False)
    entry_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    original_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    open_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    avg_fill_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    breakout_level: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    active_stop: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    target_1: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    target_2: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)  # None if qty < 2 (100% exit at T1)
    target_1_hit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    entry_risk_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    current_open_risk_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    entry_capital_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    equity_at_entry_inr: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    entry_charges_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    entry_slippage_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    holding_session_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    max_exit_session: Mapped[date] = mapped_column(Date, nullable=False)
    last_mark_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    last_mark_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mark_freshness_status: Mapped[str] = mapped_column(String(24), default="FRESH", nullable=False)  # FRESH | STALE
    exitability_status: Mapped[str] = mapped_column(String(32), default="NORMAL", nullable=False)  # NORMAL | EXIT_BLOCKED_MARKET | EXIT_PENDING_DATA
    realized_gross_pnl_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), default=Decimal("0"), nullable=False)
    realized_costs_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    realized_slippage_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    realized_net_pnl_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), default=Decimal("0"), nullable=False)
    unrealized_gross_pnl_inr: Mapped[Decimal | None] = mapped_column(Numeric(16, 2), nullable=True)
    unrealized_net_pnl_inr: Mapped[Decimal | None] = mapped_column(Numeric(16, 2), nullable=True)
    cost_schedule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    cost_schedule_version: Mapped[str] = mapped_column(String(32), nullable=False)
    fill_model_version: Mapped[str] = mapped_column(String(32), default="p5-fill-v1", nullable=False)
    correlation_snapshot_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    event_alerts_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class TradingPaperFill(Base):
    __tablename__ = "trading_paper_fills"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_p5_fill_idem"),
        Index("ix_p5_fill_pos_ts", "position_id", "fill_timestamp"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    position_id: Mapped[str] = mapped_column(String(64), ForeignKey("trading_paper_positions.id"), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(64), ForeignKey("trading_plan_snapshots.id"), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)  # BUY | SELL
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    reference_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    slippage_per_share: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    tick_rounding_delta: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0"), nullable=False)
    fill_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    gross_turnover_inr: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    brokerage_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    stt_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    exchange_txn_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    sebi_fee_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    gst_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    stamp_duty_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    dp_other_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    total_charges_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    total_slippage_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    fill_method: Mapped[str] = mapped_column(String(40), nullable=False)
    fill_quality_label: Mapped[str] = mapped_column(String(40), nullable=False)
    cost_schedule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    cost_schedule_version: Mapped[str] = mapped_column(String(32), nullable=False)
    cost_verification_status: Mapped[str] = mapped_column(String(32), default="NEEDS_VERIFICATION", nullable=False)
    observation_source_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    fill_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class TradingPaperExit(Base):
    __tablename__ = "trading_paper_exits"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_p5_exit_idem"),
        Index("ix_p5_exit_pos_ts", "position_id", "exit_timestamp"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    position_id: Mapped[str] = mapped_column(String(64), ForeignKey("trading_paper_positions.id"), nullable=False)
    fill_id: Mapped[str] = mapped_column(String(64), ForeignKey("trading_paper_fills.id"), nullable=False)
    exit_reason: Mapped[str] = mapped_column(String(48), nullable=False)
    is_partial: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger_level: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    exit_reference_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    exit_fill_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    gross_pnl_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    allocated_entry_charges_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    exit_charges_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    total_costs_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    total_slippage_inr: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"), nullable=False)
    net_pnl_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    realized_r_gross: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    realized_r_net: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    ohlc_ambiguity_stop_first: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    gap_through_stop: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    exitability_status: Mapped[str] = mapped_column(String(32), default="EXECUTED", nullable=False)
    actor: Mapped[str] = mapped_column(String(64), default="SYSTEM", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    exit_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# =============================================================================
# 4. Portfolio Snapshots, Atomic Reservations, Cost Schedules, Audit & Control
# =============================================================================


class TradingPortfolioSnapshot(Base):
    __tablename__ = "trading_portfolio_snapshots"
    __table_args__ = (Index("ix_p5_port_snap_ts", "captured_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    reference_capital_inr: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    equity_inr: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    cash_inr: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    deployed_capital_inr: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    deployed_pct: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    cash_reserve_pct: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    open_risk_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    reserved_risk_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    open_risk_pct: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    open_position_count: Mapped[int] = mapped_column(Integer, nullable=False)
    sector_exposure_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    risk_limit_breached: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    data_freshness_status: Mapped[str] = mapped_column(String(24), default="FRESH", nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class TradingPortfolioReservation(Base):
    __tablename__ = "trading_portfolio_reservations"
    __table_args__ = (
        UniqueConstraint("plan_id", name="uq_p5_resv_plan"),
        Index("ix_p5_resv_status_sec", "status", "security_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    plan_id: Mapped[str] = mapped_column(String(64), ForeignKey("trading_plan_snapshots.id"), nullable=False)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    sector_group: Mapped[str] = mapped_column(String(128), nullable=False)
    reserved_capital_inr: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    reserved_risk_inr: Mapped[Decimal] = mapped_column(Numeric(16, 2), nullable=False)
    reserved_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE", nullable=False)  # ACTIVE | CONSUMED | RELEASED
    worker_id: Mapped[str] = mapped_column(String(64), default="worker-default", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class TradingCostSchedule(Base):
    __tablename__ = "trading_cost_schedules"
    __table_args__ = (
        UniqueConstraint("broker_profile_id", "schedule_version", "effective_from", name="uq_p5_cost_sched"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    broker_profile_id: Mapped[str] = mapped_column(String(64), nullable=False)
    schedule_version: Mapped[str] = mapped_column(String(32), nullable=False)
    exchange: Mapped[str] = mapped_column(String(16), default="NSE", nullable=False)
    segment: Mapped[str] = mapped_column(String(24), default="NSE_CASH_DELIVERY", nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    verification_status: Mapped[str] = mapped_column(String(32), default="NEEDS_VERIFICATION", nullable=False)  # NEEDS_VERIFICATION | VERIFIED
    cost_label: Mapped[str] = mapped_column(String(32), default="ESTIMATED_COSTS", nullable=False)
    rates_json: Mapped[str] = mapped_column(Text, nullable=False)
    source_document: Mapped[str] = mapped_column(String(256), default="User-editable placeholder pending broker/exchange verification", nullable=False)
    approved_by: Mapped[str] = mapped_column(String(64), default="UNVERIFIED_DEFAULT", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class TradingStateEvent(Base):
    __tablename__ = "trading_state_events"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_p5_state_evt_idem"),
        Index("ix_p5_state_evt_entity", "entity_type", "entity_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(24), nullable=False)  # PLAN | POSITION | CONTROL | PORTFOLIO
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    prior_state: Mapped[str | None] = mapped_column(String(48), nullable=True)
    new_state: Mapped[str] = mapped_column(String(48), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(64), default="SYSTEM", nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    observed_values_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(32), default="5.0.0", nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class TradingMonitorControl(Base):
    __tablename__ = "trading_monitor_control"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="GLOBAL")
    mode: Mapped[str] = mapped_column(String(32), default="RUNNING", nullable=False)
    reference_capital_inr: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("300000.00"), nullable=False)
    risk_per_trade_pct: Mapped[Decimal] = mapped_column(Numeric(6, 4), default=Decimal("0.3500"), nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="Initial paper-trading active state", nullable=False)
    updated_by: Mapped[str] = mapped_column(String(64), default="SYSTEM", nullable=False)
    last_bar_watermark: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_health_check_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)
