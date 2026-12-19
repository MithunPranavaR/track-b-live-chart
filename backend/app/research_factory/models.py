"""SQLAlchemy ORM models for Migration v22 — Quant Research Factory Append-Only Experiment Registry."""
from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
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


class RfGlobalLedger(Base):
    """Singleton governance lock: cumulative global trial counter, locked pass gates, sealed holdout guard."""

    __tablename__ = "rf_global_ledger"

    ledger_id: Mapped[str] = mapped_column(String(32), primary_key=True, default="PRIMARY")
    canonical_profile: Mapped[str] = mapped_column(String(48), nullable=False, default="SWING_CNC_1_TO_5_SESSIONS")
    gate_version: Mapped[str] = mapped_column(String(48), nullable=False, default="RF_GATES_V1_STRICT")
    cost_model_version: Mapped[str] = mapped_column(String(48), nullable=False, default="NSE_CASH_COST_V1.0")
    gates_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    placebo_benchmarks_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    multi_seed_placebo_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    discovery_start_date: Mapped[date] = mapped_column(Date, nullable=False)
    discovery_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    sealed_holdout_start: Mapped[date] = mapped_column(Date, nullable=False)
    sealed_holdout_end: Mapped[date] = mapped_column(Date, nullable=False)
    sealed_holdout_used_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sealed_holdout_voided: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    backfilled_historical_trials: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_trials_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    backfill_summary_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class RfDataAuditSnapshot(Base):
    """Automated 13-point Track E0 / Phase 0 PostgreSQL warehouse audit snapshot."""

    __tablename__ = "rf_data_audit_snapshots"
    __table_args__ = (Index("ix_rf_audit_created", "created_at"),)

    audit_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    dataset_version: Mapped[str] = mapped_column(String(64), nullable=False)
    active_index_count: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    active_instrument_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    price_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    price_min_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    price_max_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    delivery_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    intraday_15m_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    intraday_15m_max_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    event_records_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pit_membership_intervals: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    checklist_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    limitations_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class RfFeatureRegistry(Base):
    """Permanent versioned feature catalogue with strict role classification & empirical evidence card."""

    __tablename__ = "rf_feature_registry"
    __table_args__ = (
        UniqueConstraint("feature_code", "version", name="uq_rf_feat_code_ver"),
        Index("ix_rf_feat_family_role", "family", "feature_role"),
    )

    feature_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    feature_code: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(24), nullable=False, default="1.0.0")
    canonical_name: Mapped[str] = mapped_column(String(140), nullable=False)
    family: Mapped[str] = mapped_column(String(48), nullable=False)
    feature_role: Mapped[str] = mapped_column(String(32), nullable=False, default="ALPHA_PREDICTOR")  # ALPHA_PREDICTOR | CONDITIONAL_FILTER | EXECUTION_RISK
    policy_lane: Mapped[str] = mapped_column(String(32), nullable=False, default="CORE_5D_LONG_ONLY")  # CORE_5D_LONG_ONLY | SANDBOX_EXPERIMENTAL
    description: Mapped[str] = mapped_column(Text, nullable=False)
    economic_hypothesis: Mapped[str] = mapped_column(Text, nullable=False)
    formula_spec: Mapped[str] = mapped_column(Text, nullable=False)
    input_source: Mapped[str] = mapped_column(String(64), nullable=False)
    pit_timestamp_rule: Mapped[str] = mapped_column(String(128), nullable=False)
    lookback_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    expected_direction: Mapped[str] = mapped_column(String(24), nullable=False, default="POSITIVE")
    missing_data_behavior: Mapped[str] = mapped_column(String(96), nullable=False, default="SKIP_AS_MISSING_NEVER_ZERO")
    empirical_status: Mapped[str] = mapped_column(String(48), nullable=False, default="UNTESTED")
    evidence_card_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class RfExperimentRegistry(Base):
    """Append-only immutable experiment ledger — duplicate config_hash is refused, failed runs stay forever."""

    __tablename__ = "rf_experiment_registry"
    __table_args__ = (
        UniqueConstraint("config_hash", name="uq_rf_exp_config_hash"),
        Index("ix_rf_exp_kind_verdict", "experiment_kind", "gate_verdict"),
        Index("ix_rf_exp_family_created", "strategy_family", "created_at"),
    )

    experiment_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    experiment_kind: Mapped[str] = mapped_column(String(32), nullable=False)  # STAGE0_SANITY | STAGE1_SINGLE_SIGNAL | STAGE2_STRATEGY_ZOO | STAGE3_COMBINATION | STAGE4_ROBUSTNESS | BACKFILLED_HISTORICAL
    strategy_family: Mapped[str] = mapped_column(String(48), nullable=False)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    hypothesis_text: Mapped[str] = mapped_column(Text, nullable=False)
    economic_rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    policy_lane: Mapped[str] = mapped_column(String(32), nullable=False, default="CORE_5D_LONG_ONLY")  # CORE_5D_LONG_ONLY | SANDBOX_EXPERIMENTAL
    scope_category: Mapped[str] = mapped_column(String(40), nullable=False, default="SWING_1_TO_5D")  # SWING_1_TO_5D | FEATURE_LOOKBACK_ONLY | POSITIONAL_OUT_OF_SCOPE | INTRADAY_OUT_OF_SCOPE | EXPERIMENTAL_GRID_SWING | UNCLASSIFIED_REQUIRES_REVIEW
    execution_profile: Mapped[str] = mapped_column(String(48), nullable=False, default="SWING_CNC_1_TO_5_SESSIONS")
    holding_horizon_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_origin: Mapped[str] = mapped_column(String(32), nullable=False, default="LIBRARY")  # LIBRARY | USER | AI_AGENT | BACKFILLED_HISTORICAL
    parent_experiment_id: Mapped[str | None] = mapped_column(String(36), nullable=True)

    # Reproducibility & multiple-testing accounting
    trial_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    trials_in_batch: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    dataset_version: Mapped[str] = mapped_column(String(64), nullable=False)
    code_version: Mapped[str] = mapped_column(String(48), nullable=False)
    cost_model_version: Mapped[str] = mapped_column(String(48), nullable=False)
    broker_profile: Mapped[str] = mapped_column(String(24), nullable=False, default="ZERODHA")
    settlement_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="CNC_DELIVERY")
    universe_mode: Mapped[str] = mapped_column(String(48), nullable=False, default="ACTIVE_UNION")
    survivorship_flag: Mapped[str] = mapped_column(String(48), nullable=False, default="SURVIVORSHIP_UPPER_BOUND")
    pit_qualification: Mapped[str] = mapped_column(String(48), nullable=False, default="SURVIVORSHIP_UPPER_BOUND")
    random_seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    placebo_matched_net_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    placebo_z_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    uses_sealed_holdout: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Core Net-of-Cost Performance & Statistical Metrics
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="COMPLETED")
    gate_verdict: Mapped[str] = mapped_column(String(48), nullable=False, default="REJECTED_NO_EDGE")
    total_trades: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    win_rate_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_win_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_loss_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    gross_expectancy_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_expectancy_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    excess_vs_placebo_gross_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    excess_vs_placebo_net_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_profit_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_return_gross_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_return_net_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_cost_drag_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_drawdown_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    worst_trade_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    sharpe_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    sortino_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    newey_west_t: Mapped[float | None] = mapped_column(Float, nullable=True)
    newey_west_p: Mapped[float | None] = mapped_column(Float, nullable=True)
    bh_fdr_q: Mapped[float | None] = mapped_column(Float, nullable=True)
    dsr_prob: Mapped[float | None] = mapped_column(Float, nullable=True)
    pbo_prob: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_2x_expectancy_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    oos_to_is_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    positive_years_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    plateau_retention: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Structured full evidence payloads
    config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    metrics_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    cost_decomposition_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    regime_breakdown_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    gate_checks_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    skeptic_audit_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    entry_spec_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    exit_spec_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    loss_attribution_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    result_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class RfExperimentTrade(Base):
    """Per-trade audit record for event-driven Research Factory simulations."""

    __tablename__ = "rf_experiment_trades"
    __table_args__ = (
        Index("ix_rf_trades_exp", "experiment_id"),
        Index("ix_rf_trades_sym_entry", "symbol", "entry_date"),
    )

    trade_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    experiment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("rf_experiment_registry.experiment_id", ondelete="CASCADE"), nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    sector_bucket: Mapped[str] = mapped_column(String(64), nullable=False, default="UNCLASSIFIED")
    liquidity_bucket: Mapped[str] = mapped_column(String(24), nullable=False, default="MID_CAP")
    signal_date: Mapped[date] = mapped_column(Date, nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    exit_date: Mapped[date] = mapped_column(Date, nullable=False)
    entry_price_raw: Mapped[float] = mapped_column(Float, nullable=False)
    entry_price_fill: Mapped[float] = mapped_column(Float, nullable=False)
    exit_price_raw: Mapped[float] = mapped_column(Float, nullable=False)
    exit_price_fill: Mapped[float] = mapped_column(Float, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    holding_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    exit_reason: Mapped[str] = mapped_column(String(48), nullable=False)
    gross_pnl_inr: Mapped[float] = mapped_column(Float, nullable=False)
    total_cost_inr: Mapped[float] = mapped_column(Float, nullable=False)
    net_pnl_inr: Mapped[float] = mapped_column(Float, nullable=False)
    gross_ret_pct: Mapped[float] = mapped_column(Float, nullable=False)
    net_ret_pct: Mapped[float] = mapped_column(Float, nullable=False)
    regime_at_entry: Mapped[str] = mapped_column(String(32), nullable=False, default="UNKNOWN")
    cost_breakdown_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class RfExperimentEquity(Base):
    """Daily mark-to-market portfolio equity, T+1 unsettled cash, inventory, and drawdown curve."""

    __tablename__ = "rf_experiment_equity"
    __table_args__ = (
        UniqueConstraint("experiment_id", "trade_date", name="uq_rf_eq_exp_date"),
        Index("ix_rf_eq_exp", "experiment_id"),
    )

    point_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    experiment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("rf_experiment_registry.experiment_id", ondelete="CASCADE"), nullable=False
    )
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    equity_inr: Mapped[float] = mapped_column(Float, nullable=False)
    cash_inr: Mapped[float] = mapped_column(Float, nullable=False)
    unsettled_cash_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    deployed_inr: Mapped[float] = mapped_column(Float, nullable=False)
    open_positions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    realized_pnl_cum_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    unrealized_pnl_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    drawdown_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    benchmark_equity_inr: Mapped[float] = mapped_column(Float, nullable=False)


class RfIdeaBacklog(Base):
    """Persistent AI Researcher / User Idea Inbox & Diagnostic Learning Memory."""

    __tablename__ = "rf_idea_backlog"
    __table_args__ = (
        Index("ix_rf_idea_status", "status"),
        Index("ix_rf_idea_spec_hash", "spec_hash"),
    )

    idea_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    hypothesis_text: Mapped[str] = mapped_column(Text, nullable=False)
    economic_rationale: Mapped[str] = mapped_column(Text, nullable=False)
    strategy_family: Mapped[str] = mapped_column(String(48), nullable=False)
    policy_lane: Mapped[str] = mapped_column(String(32), nullable=False, default="SANDBOX_EXPERIMENTAL")
    source_origin: Mapped[str] = mapped_column(String(32), nullable=False, default="AI_AGENT")  # USER | AI_AGENT | LITERATURE | REEL_BOOK
    parent_experiment_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    spec_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    spec_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PROPOSED")  # PROPOSED | QUEUED | RUNNING | COMPLETED_PASS | COMPLETED_REJECTED | DUPLICATE_SKIPPED
    linked_experiment_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    skeptic_verdict: Mapped[str | None] = mapped_column(String(32), nullable=True)  # PENDING | APPROVED | CHALLENGED | REJECTED
    skeptic_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    learnings_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    intended_entry_rule: Mapped[str] = mapped_column(Text, nullable=False, default="")
    intended_exit_rule: Mapped[str] = mapped_column(Text, nullable=False, default="")
    max_holding_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    cost_assumption: Mapped[str] = mapped_column(String(64), nullable=False, default="SWING_CNC_1_TO_5_SESSIONS")
    expected_effect: Mapped[str] = mapped_column(Text, nullable=False, default="")
    validation_method: Mapped[str] = mapped_column(Text, nullable=False, default="")
    priority_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    data_readiness_status: Mapped[str] = mapped_column(String(32), nullable=False, default="READY")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class RfMacroSeriesDaily(Base):
    """Isolated research macro daily series (e.g., official India VIX) — never modifies frozen v3.0 tables."""

    __tablename__ = "rf_macro_series_daily"
    __table_args__ = (
        UniqueConstraint("series_code", "trade_date", name="uq_rf_macro_series_date"),
        Index("ix_rf_macro_lookup", "series_code", "trade_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    series_code: Mapped[str] = mapped_column(String(48), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class RfSwingEntryStudy(Base):
    """Immutable Phase E2.2 Intraday-Confirmed Swing Entry study (Variants A..H, max 5D CNC delivery)."""

    __tablename__ = "rf_swing_entry_studies"
    __table_args__ = (
        UniqueConstraint("config_hash", name="uq_rf_entry_study_hash"),
        Index("ix_rf_entry_pool_var", "candidate_pool_name", "entry_variant_code"),
    )

    study_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    linked_experiment_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    candidate_pool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_variant_code: Mapped[str] = mapped_column(String(16), nullable=False)  # A..H
    entry_variant_name: Mapped[str] = mapped_column(String(140), nullable=False)
    broker_profile: Mapped[str] = mapped_column(String(24), nullable=False, default="ZERODHA")
    pit_qualification: Mapped[str] = mapped_column(String(48), nullable=False, default="PARTIAL_INTRADAY_15M_SUBSET")
    date_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    date_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    total_candidates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    filled_trades: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    partial_fills_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unfilled_candidates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fill_probability_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    avg_entry_delay_minutes: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    entry_price_diff_bps: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    total_slippage_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    total_cnc_charges_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    ret_1d_net_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_2d_net_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_3d_net_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_4d_net_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_5d_net_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_mfe_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_mae_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_expectancy_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    excess_vs_matched_placebo_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_2x_net_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_profit_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    win_rate_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    payoff_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    portfolio_return_net_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_drawdown_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    skeptic_audit_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    metrics_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class RfIntradayBackfillChunk(Base):
    """Persistent chunk-level resume ledger for unselected Upstox V3 15m discovery backfill (2023-11-10..2026-06-30)."""

    __tablename__ = "rf_intraday_15m_backfill_chunks"
    __table_args__ = (
        UniqueConstraint("instrument_id", "chunk_start", "chunk_end", name="uq_rf_15m_chunk_inst_range"),
        Index("ix_rf_15m_chunk_status", "status"),
        Index("ix_rf_15m_chunk_sym", "symbol"),
    )

    chunk_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    instrument_id: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(64), nullable=False)
    chunk_start: Mapped[date] = mapped_column(Date, nullable=False)
    chunk_end: Mapped[date] = mapped_column(Date, nullable=False)
    expected_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    acquired_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bars_fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bars_inserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    # COMPLETED_POPULATED | COMPLETED_PRE_LISTING_EMPTY | COMPLETED_UPSTOX_EMPTY | COMPLETED_ALREADY_IN_DB | FAILED_RETRYABLE
    payload_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class RfForwardShadowSession(Base):
    """Daily post-holdout (>2026-12-18) Forward Execution Shadow Session summary (append-only per session_date)."""

    __tablename__ = "rf_forward_shadow_sessions"
    __table_args__ = (
        UniqueConstraint("session_date", name="uq_rf_fwd_shadow_session_date"),
        Index("ix_rf_fwd_shadow_session_status", "status"),
    )

    session_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    frozen_config_version: Mapped[str] = mapped_column(String(64), nullable=False)
    frozen_config_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(48), nullable=False, default="LIVE_MARKET_SHADOW_SIMULATION")
    primary_broker: Mapped[str] = mapped_column(String(24), nullable=False, default="ZERODHA")
    secondary_broker: Mapped[str] = mapped_column(String(24), nullable=False, default="UPSTOX")
    universe_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    candidates_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    admitted_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unfilled_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    live_quote_coverage_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    full_depth_coverage_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    median_quoted_spread_bps: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="CAPTURED")
    notes_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class RfForwardShadowLedger(Base):
    """Strictly append-only Forward Execution Shadow Ledger (>2026-12-18 ONLY).

    INVARIANTS:
    - ZERO UPDATE or DELETE statements are permitted on this table; every lifecycle transition
      appends a new immutable event row linked by `candidate_uid` and incrementing `sequence_no`.
    - Explicitly distinguishes `LIVE_MARKET_SHADOW_SIMULATION` (quote-based estimates) from
      actual broker fills (which do not exist; zero live broker order routes).
    - Separates Primary (`ZERODHA`) and Secondary (`UPSTOX`) CNC cost, sizing, and net returns
      strictly into distinct columns — never merged.
    """

    __tablename__ = "rf_forward_shadow_ledger"
    __table_args__ = (
        UniqueConstraint("candidate_uid", "sequence_no", name="uq_rf_fwd_shadow_cand_seq"),
        Index("ix_rf_fwd_shadow_sig_date", "signal_date"),
        Index("ix_rf_fwd_shadow_sym_date", "symbol", "signal_date"),
        Index("ix_rf_fwd_shadow_event_type", "event_type"),
    )

    ledger_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    candidate_uid: Mapped[str] = mapped_column(String(64), nullable=False)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    # SIGNAL_CAPTURED | ENTRY_SIMULATED_FILLED | ENTRY_REJECTED | ENTRY_UNFILLED | DAILY_MTM_MARK | EXIT_UNFILLED_CIRCUIT | EXIT_OBSERVED_CLOSED
    execution_fill_type: Mapped[str] = mapped_column(
        String(48), nullable=False, default="LIVE_MARKET_SHADOW_SIMULATION"
    )

    # 1. Signal Metadata (Frozen v3.0 Rules)
    signal_date: Mapped[date] = mapped_column(Date, nullable=False)
    signal_timestamp_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(64), nullable=False)
    sector_bucket: Mapped[str] = mapped_column(String(64), nullable=False, default="UNCLASSIFIED")
    liquidity_bucket: Mapped[str] = mapped_column(String(24), nullable=False, default="MID_CAP")
    frozen_config_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    v3_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    v3_verdict: Mapped[str] = mapped_column(String(32), nullable=False, default="UNKNOWN")
    trigger_price: Mapped[float] = mapped_column(Float, nullable=False)
    stop_price: Mapped[float] = mapped_column(Float, nullable=False)
    target_1_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_2_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    signal_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    admission_status: Mapped[str] = mapped_column(String(40), nullable=False)
    rejection_or_unfilled_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 2. Live Market Price & Depth Observation
    quote_timestamp_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    quote_source: Mapped[str] = mapped_column(String(48), nullable=False, default="UPSTOX_V2_MARKET_QUOTE")
    quote_quality_status: Mapped[str] = mapped_column(String(40), nullable=False, default="UNAVAILABLE")
    ltp: Mapped[float | None] = mapped_column(Float, nullable=True)
    best_bid: Mapped[float | None] = mapped_column(Float, nullable=True)
    best_ask: Mapped[float | None] = mapped_column(Float, nullable=True)
    bid_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ask_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quoted_spread_bps: Mapped[float | None] = mapped_column(Float, nullable=True)
    depth_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    # 3. Entry & Execution Observation (Quote-Based Simulation)
    open_0915_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    confirmation_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    confirmation_timestamp_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    simulated_entry_fill_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    quote_based_slippage_bps: Mapped[float | None] = mapped_column(Float, nullable=True)
    assumed_slippage_bps: Mapped[float] = mapped_column(Float, nullable=False, default=12.5)
    slippage_delta_bps: Mapped[float | None] = mapped_column(Float, nullable=True)

    # 4. Primary Benchmark: Zerodha CNC (Strictly Separate)
    zerodha_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    zerodha_notional_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    zerodha_planned_risk_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    zerodha_capital_util_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    zerodha_brokerage_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    zerodha_stt_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    zerodha_dp_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    zerodha_other_charges_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    zerodha_total_cost_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    zerodha_net_pnl_inr: Mapped[float | None] = mapped_column(Float, nullable=True)
    zerodha_net_ret_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    zerodha_equity_impact_pct: Mapped[float | None] = mapped_column(Float, nullable=True)

    # 5. Secondary Comparison: Upstox CNC (Strictly Separate — NEVER Merged with Zerodha)
    upstox_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    upstox_notional_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    upstox_planned_risk_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    upstox_capital_util_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    upstox_brokerage_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    upstox_stt_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    upstox_dp_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    upstox_other_charges_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    upstox_total_cost_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    upstox_net_pnl_inr: Mapped[float | None] = mapped_column(Float, nullable=True)
    upstox_net_ret_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    upstox_equity_impact_pct: Mapped[float | None] = mapped_column(Float, nullable=True)

    # 6. Observable Exit & 1–5 Session Outcome
    exit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    exit_timestamp_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exit_status: Mapped[str] = mapped_column(String(40), nullable=False, default="PENDING_OBSERVATION")
    observable_exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    holding_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unfilled_exit_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

