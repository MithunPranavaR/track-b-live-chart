"""Isolated PostgreSQL ORM Models for Strategy Evolution Lab (`evo_*`, Migration v32).

Twelve isolated tables covering all 4 strategy domains (`INDEX_FNO`, `EQUITY_SWING`,
`NSE_SWING_ENGINE`, `MULTIBAGGER`) without altering any existing Market Lab table.
"""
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


class EvoDomainGovernance(Base):
    """Per-domain sealed holdouts, cumulative trial counter, locked gates & active champion pointer."""

    __tablename__ = "evo_domain_governance"

    domain: Mapped[str] = mapped_column(String(32), primary_key=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(48), nullable=False)
    is_start: Mapped[date] = mapped_column(Date, nullable=False)
    is_end: Mapped[date] = mapped_column(Date, nullable=False)
    oos_start: Mapped[date] = mapped_column(Date, nullable=False)
    oos_end: Mapped[date] = mapped_column(Date, nullable=False)
    sealed_holdout_start: Mapped[date] = mapped_column(Date, nullable=False)
    sealed_holdout_end: Mapped[date] = mapped_column(Date, nullable=False)
    sealed_holdout_uses: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_trials_logged: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ingested_historical_trials: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    active_champion_version_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    gates_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    cadence_mode: Mapped[str] = mapped_column(String(48), nullable=False, default="MARKET_SHADOW_AND_NIGHTLY")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class EvoStrategyVersion(Base):
    """Immutable versioned strategy registry (`v1 -> v2 -> ...`) across all 4 domains."""

    __tablename__ = "evo_strategy_versions"
    __table_args__ = (
        UniqueConstraint("domain", "strategy_key", "version_num", name="uq_evo_strat_domain_key_ver"),
        Index("ix_evo_strat_domain_status", "domain", "status"),
        Index("ix_evo_strat_config_hash", "config_hash"),
    )

    version_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    domain: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    strategy_key: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    version_num: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    parent_version_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_hypothesis_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="BASELINE")
    # BASELINE | CHAMPION | CHALLENGER | CANDIDATE | REJECTED | QUARANTINED
    params_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    rule_patch_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    promotion_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    promoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EvoExperiment(Base):
    """Permanent record of every historical backtest, sweep, WF validation, and Champion-Challenger test."""

    __tablename__ = "evo_experiments"
    __table_args__ = (
        Index("ix_evo_exp_domain_created", "domain", "created_at"),
        Index("ix_evo_exp_domain_hash", "domain", "config_hash"),
        Index("ix_evo_exp_verdict", "domain", "verdict"),
    )

    experiment_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    domain: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    version_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("evo_strategy_versions.version_id", ondelete="SET NULL"), nullable=True, index=True)
    strategy_key: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    source_run_id: Mapped[str | None] = mapped_column(String(96), nullable=True, index=True)
    run_kind: Mapped[str] = mapped_column(String(40), nullable=False, default="HISTORICAL_INGEST")
    # HISTORICAL_INGEST | PARAMETER_SWEEP | OPTUNA_SEARCH | WALK_FORWARD | CHALLENGER_TEST | SHADOW_EVAL
    instrument_scope: Mapped[str] = mapped_column(String(120), nullable=False, default="UNIVERSE")
    timeframe: Mapped[str] = mapped_column(String(24), nullable=False, default="1d")
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    split_tag: Mapped[str] = mapped_column(String(32), nullable=False, default="IN_SAMPLE")
    # IN_SAMPLE | WALK_FORWARD_OOS | SEALED_HOLDOUT | LIVE_SHADOW | LEGACY_INGESTED
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    params_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    total_trades: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped_signals: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    win_rate_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_expectancy_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_2x_expectancy_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    placebo_excess_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    profit_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_drawdown_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    sharpe_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    oos_to_is_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    positive_wf_folds_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    dsr_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    bh_fdr_q: Mapped[float | None] = mapped_column(Float, nullable=True)
    pbo_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    trial_number_at_eval: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    verdict: Mapped[str] = mapped_column(String(48), nullable=False, default="RECORDED")
    # RECORDED | PROMOTED_CHAMPION | CHALLENGER_PASS | REJECTED_GATES | REJECTED_OVERFIT | REJECTED_LOW_SAMPLE | FAILED_EXEC
    gate_failures_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    metrics_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class EvoTradeMemory(Base):
    """Permanent structured memory of EVERY trade (win, loss, breakeven) + 24-D PIT cross-app context."""

    __tablename__ = "evo_trade_memory"
    __table_args__ = (
        UniqueConstraint("domain", "source_trade_key", name="uq_evo_trade_domain_src_key"),
        Index("ix_evo_trade_domain_strat_outcome", "domain", "strategy_key", "outcome_label"),
        Index("ix_evo_trade_domain_date", "domain", "entry_date"),
        Index("ix_evo_trade_symbol", "symbol"),
    )

    memory_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    domain: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    experiment_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("evo_experiments.experiment_id", ondelete="SET NULL"), nullable=True, index=True)
    version_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    strategy_key: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    source_trade_key: Mapped[str] = mapped_column(String(160), nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="HISTORICAL")
    # HISTORICAL | LIVE_SHADOW

    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    instrument_key: Mapped[str | None] = mapped_column(String(96), nullable=True)
    sector: Mapped[str | None] = mapped_column(String(96), nullable=True)
    direction: Mapped[str] = mapped_column(String(12), nullable=False, default="LONG")
    timeframe: Mapped[str] = mapped_column(String(24), nullable=False, default="1d")

    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    entry_time_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    exit_time_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    expected_entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    actual_exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    quantity: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    gross_pnl_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    charges_and_slippage_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    tax_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    net_pnl_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    net_return_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    r_multiple: Mapped[float | None] = mapped_column(Float, nullable=True)
    mfe_r: Mapped[float | None] = mapped_column(Float, nullable=True)
    mae_r: Mapped[float | None] = mapped_column(Float, nullable=True)
    holding_bars: Mapped[int | None] = mapped_column(Integer, nullable=True)

    outcome_label: Mapped[str] = mapped_column(String(16), nullable=False, default="BREAKEVEN")
    # WIN | LOSS | BREAKEVEN
    exit_reason: Mapped[str] = mapped_column(String(160), nullable=False, default="UNKNOWN")
    primary_attribution_code: Mapped[str | None] = mapped_column(String(48), nullable=True, index=True)
    pit_context_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    context_vector_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class EvoSignalSkipMemory(Base):
    """Permanent record of non-traded / filtered / budget-skipped signals + counterfactual outcomes."""

    __tablename__ = "evo_signal_skips_memory"
    __table_args__ = (
        UniqueConstraint("domain", "source_skip_key", name="uq_evo_skip_domain_key"),
        Index("ix_evo_skip_domain_reason", "domain", "skip_reason"),
    )

    skip_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    domain: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    experiment_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    strategy_key: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    source_skip_key: Mapped[str] = mapped_column(String(160), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    direction: Mapped[str] = mapped_column(String(12), nullable=False, default="LONG")
    trigger_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    skip_reason: Mapped[str] = mapped_column(String(128), nullable=False)
    counterfactual_5bar_ret_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    details_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class EvoFailureAttribution(Base):
    """Structured failure & success root-cause attribution + similar-scenario stats + optional Ollama notes."""

    __tablename__ = "evo_failure_attributions"
    __table_args__ = (
        UniqueConstraint("memory_id", name="uq_evo_attr_memory_id"),
        Index("ix_evo_attr_domain_cause", "domain", "primary_cause"),
    )

    attribution_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    memory_id: Mapped[str] = mapped_column(String(64), ForeignKey("evo_trade_memory.memory_id", ondelete="CASCADE"), nullable=False)
    domain: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    strategy_key: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    outcome_label: Mapped[str] = mapped_column(String(16), nullable=False)
    primary_cause: Mapped[str] = mapped_column(String(48), nullable=False)
    secondary_causes_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    evidence_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    similar_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    similar_loss_rate_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    sample_reliability: Mapped[str] = mapped_column(String(32), nullable=False, default="SMALL_SAMPLE_UNRELIABLE")
    attribution_confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    confidence_tier: Mapped[str] = mapped_column(String(16), nullable=False, default="MEDIUM")
    rules_version: Mapped[str] = mapped_column(String(48), nullable=False, default="ATTR_RULES_V2.0_MULTICAUSE")
    independent_episodes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    effective_sample_size: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    ai_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_model_used: Mapped[str | None] = mapped_column(String(48), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class EvoHypothesis(Base):
    """Research hypotheses mined from n>=30 statistically supported failure/success clusters."""

    __tablename__ = "evo_hypotheses"
    __table_args__ = (
        Index("ix_evo_hyp_domain_status", "domain", "status"),
    )

    hypothesis_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    domain: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    strategy_key: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(220), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    target_cause_code: Mapped[str] = mapped_column(String(48), nullable=False)
    proposed_mutation_type: Mapped[str] = mapped_column(String(48), nullable=False)
    # REGIME_FILTER | RS_FILTER | EVENT_AVOIDANCE | PATTERN_CONFIRMATION | EXIT_REFINEMENT | PARAM_SWEEP | DELIVERY_FILTER
    proposed_patch_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    fingerprint_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    supporting_sample_n: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cluster_loss_rate_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    baseline_loss_rate_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    p_value_is: Mapped[float | None] = mapped_column(Float, nullable=True)
    priority_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PROPOSED")
    # PROPOSED | TESTING | VALIDATED_PROMOTED | REJECTED | BLOCKED_GRAVEYARD | BLOCKED_SMALL_SAMPLE
    linked_experiment_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ollama_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class EvoRejectedGraveyard(Base):
    """Permanent anti-repetition store: remembers every failed variant & bug pattern so dead ends never repeat."""

    __tablename__ = "evo_rejected_graveyard"
    __table_args__ = (
        UniqueConstraint("domain", "fingerprint_hash", name="uq_evo_graveyard_domain_fp"),
    )

    graveyard_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    domain: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    strategy_key: Mapped[str] = mapped_column(String(96), nullable=False)
    fingerprint_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str] = mapped_column(String(240), nullable=False)
    failure_reasons_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    metrics_snapshot_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    source_experiment_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    times_blocked: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class EvoShadowSession(Base):
    """Live read-only Upstox WebSocket V3 shadow-testing session telemetry."""

    __tablename__ = "evo_shadow_sessions"

    session_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    session_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    feed_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="UPSTOX_WS_V3_READONLY")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="IDLE")
    # IDLE | CONNECTING | LIVE_OBSERVING | MARKET_CLOSED | STALE_ALERT | STOPPED | ERROR
    subscribed_instruments_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ticks_received: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    signals_generated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    positions_opened: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    positions_closed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reconnect_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_tick_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class EvoShadowPosition(Base):
    """Live paper-only shadow positions across all 4 domains (zero real orders)."""

    __tablename__ = "evo_shadow_positions"
    __table_args__ = (
        Index("ix_evo_shadow_pos_domain_status", "domain", "status"),
    )

    position_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    session_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("evo_shadow_sessions.session_id", ondelete="SET NULL"), nullable=True)
    domain: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    version_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    strategy_key: Mapped[str] = mapped_column(String(96), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(96), nullable=False)
    direction: Mapped[str] = mapped_column(String(12), nullable=False, default="LONG")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="OPEN")
    # OPEN | CLOSED | CANCELLED_UNFILLED

    signal_time_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    signal_price: Mapped[float] = mapped_column(Float, nullable=False)
    simulated_fill_price: Mapped[float] = mapped_column(Float, nullable=False)
    stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    quantity: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    latest_ltp: Mapped[float] = mapped_column(Float, nullable=False)
    mfe_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    mae_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    estimated_slippage_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    estimated_charges_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    unrealized_or_net_pnl_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    net_return_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    pit_context_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    linked_memory_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class EvoSchedulerJob(Base):
    """Persistent job queue for nightly post-close research, market-hours shadow & on-demand sweeps."""

    __tablename__ = "evo_scheduler_jobs"
    __table_args__ = (
        Index("ix_evo_jobs_status_created", "status", "created_at"),
    )

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    domain: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    job_type: Mapped[str] = mapped_column(String(48), nullable=False)
    # MEMORY_INGEST | ATTRIBUTION_AND_HYPOTHESES | CHALLENGER_CYCLE | OPTUNA_SWEEP | NIGHTLY_FULL_CYCLE | LIVE_SHADOW_TICK
    trigger_source: Mapped[str] = mapped_column(String(32), nullable=False, default="ON_DEMAND")
    # ON_DEMAND | NIGHTLY_SCHEDULE | MARKET_HOURS
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="QUEUED")
    # QUEUED | RUNNING | COMPLETED | FAILED | ABANDONED_RECOVERED | DEAD_LETTER
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    fencing_token: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_retries: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    dead_letter_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    checkpoint_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    result_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class EvoSystemHeartbeat(Base):
    """Autonomous Operations health telemetry & watchdog alerts (honest live/stale/closed status)."""

    __tablename__ = "evo_system_heartbeats"

    component: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="IDLE")
    # RUNNING | IDLE | MARKET_CLOSED | CONNECTING | DATA_STALE | DEGRADED | ERROR | STOPPED | HEALTHY
    execution_state: Mapped[str] = mapped_column(String(32), nullable=False, default="IDLE")
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    hostname: Mapped[str | None] = mapped_column(String(128), nullable=True)
    software_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    current_job: Mapped[str | None] = mapped_column(String(128), nullable=True)
    current_domain: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_successful_experiment_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ws_connection_state: Mapped[str] = mapped_column(String(32), nullable=False, default="DISCONNECTED")
    last_received_tick_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_market_data_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fencing_token: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uptime_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    last_heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    metrics_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    alert_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class EvoWorkerLease(Base):
    """Database-backed singleton lease + monotonic fencing token preventing duplicate workers/jobs."""

    __tablename__ = "evo_worker_leases"

    lease_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    worker_id: Mapped[str] = mapped_column(String(128), nullable=False)
    pid: Mapped[int] = mapped_column(Integer, nullable=False)
    hostname: Mapped[str] = mapped_column(String(128), nullable=False)
    software_version: Mapped[str] = mapped_column(String(64), nullable=False)
    fencing_token: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    # ACTIVE | RELEASED | EXPIRED_RECOVERED
    current_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    current_domain: Mapped[str | None] = mapped_column(String(32), nullable=True)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    last_renewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EvoIngestionReconciliation(Base):
    """Per-domain & per-source ingestion accounting, provenance, deduplication & PIT zero-leak audit."""

    __tablename__ = "evo_ingestion_reconciliation"
    __table_args__ = (
        UniqueConstraint("domain", "source_name", "record_kind", name="uq_evo_recon_dom_src_kind"),
    )

    reconciliation_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    domain: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    source_name: Mapped[str] = mapped_column(String(96), nullable=False)
    record_kind: Mapped[str] = mapped_column(String(24), nullable=False, default="TRADES")
    # TRADES | SKIPS
    source_row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    deduplicated_available_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ingested_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    explicitly_excluded_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pending_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    missing_data_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pit_leak_violations_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    exclusion_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    earliest_ts: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latest_ts: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_successful_ingestion_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    checkpoint_cursor: Mapped[str | None] = mapped_column(String(160), nullable=True)
    source_provenance: Mapped[str] = mapped_column(String(240), nullable=False, default="")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class EvoOpsEvent(Base):
    """Immutable 24/7 Operations & Research Monitor event log (startups, restarts, gaps, WS duration, ticks, integrity)."""

    __tablename__ = "evo_ops_events"
    __table_args__ = (
        Index("ix_evo_ops_ev_type_ts", "event_type", "event_time_utc"),
        Index("ix_evo_ops_ev_sev_ts", "severity", "event_time_utc"),
    )

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    # WORKER_STARTUP | WORKER_SHUTDOWN | WORKER_RESTART | LEASE_RECOVERY | HEARTBEAT_GAP_DETECTED
    # WS_CONNECTED | WS_DISCONNECTED | WS_RECONNECT | GENUINE_TICK_RECEIVED | STALE_JOB_RECOVERED
    # INTEGRITY_CHECK_PASS | INTEGRITY_VIOLATION | DAILY_REPORT_GENERATED | WEEKLY_REPORT_GENERATED
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="INFO")
    # INFO | WARN | CRITICAL
    component: Mapped[str] = mapped_column(String(64), nullable=False, default="evolution_worker")
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    fencing_token: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    numeric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    details_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    event_time_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False, index=True)


class EvoOpsReport(Base):
    """Automated Daily Research Reports & Weekly Strategy-Evolution Reports (JSON + Markdown artifacts)."""

    __tablename__ = "evo_ops_reports"
    __table_args__ = (
        UniqueConstraint("report_kind", "period_key", name="uq_evo_ops_report_kind_period"),
        Index("ix_evo_ops_report_kind_gen", "report_kind", "generated_at_utc"),
    )

    report_id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    report_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    # DAILY | WEEKLY
    period_key: Mapped[str] = mapped_column(String(32), nullable=False)
    # YYYY-MM-DD (IST) for DAILY, YYYY-Www (ISO week) for WEEKLY
    window_start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    integrity_clean: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    uptime_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    restart_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    genuine_ticks_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    experiments_succeeded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    experiments_failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    summary_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    markdown_body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    artifact_md_path: Mapped[str | None] = mapped_column(String(300), nullable=True)
    artifact_json_path: Mapped[str | None] = mapped_column(String(300), nullable=True)
    generated_by_worker: Mapped[str | None] = mapped_column(String(128), nullable=True)
    generated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
