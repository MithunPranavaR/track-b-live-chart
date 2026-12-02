"""SQLAlchemy ORM Persistence Models for Phase 3 Eligibility Screening & 100-Point Ranking (Section 17).

Migration v7 (`007_phase3_screening_tables`).
- Uses fixed-precision Numeric(10, 4) (Decimal) for all scores and coverage percentages.
- Preserves superseded runs via `supersedes_run_id` (immutable audit trail).
- Unique constraints prevent duplicate results per (screening_run_id, security_key) and
  duplicate identical reasons per (screening_result_id, reason_code, source_feature).
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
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


class ScreeningModelRegistry(Base):
    __tablename__ = "screening_model_registry"
    __table_args__ = (
        UniqueConstraint("model_version", "config_hash", name="uq_p3_model_ver_hash"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_version: Mapped[str] = mapped_column(String(32), nullable=False)
    model_name: Mapped[str] = mapped_column(String(96), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    config_json: Mapped[str] = mapped_column(Text, nullable=False)
    effective_from_session: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="system", nullable=False)
    change_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ScreeningRun(Base):
    __tablename__ = "screening_runs"
    __table_args__ = (
        Index("ix_p3_runs_session", "scan_session", "created_at"),
        Index("ix_p3_runs_status", "status", "scan_session"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    scan_session: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False)
    expected_security_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    terminal_result_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    eligible_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    candidate_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pre_breakout_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    watchlist_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    blocked_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    data_incomplete_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    input_snapshot_bundle_id: Mapped[str] = mapped_column(String(64), nullable=False)
    phase1_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phase2_run_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("feature_calculation_runs.id"), nullable=True)
    model_version: Mapped[str] = mapped_column(String(32), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    data_mode: Mapped[str] = mapped_column(String(32), default="LIVE_OFFICIAL", nullable=False)
    market_score_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    benchmarks_summary_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    coverage_by_index_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    metrics_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    alerts_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    supersedes_run_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("screening_runs.id"), nullable=True)
    replay_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_latest_for_session: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ScreeningRunCheckpoint(Base):
    __tablename__ = "screening_run_checkpoints"
    __table_args__ = (
        UniqueConstraint("screening_run_id", "partition_key", name="uq_p3_run_ckpt"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    screening_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("screening_runs.id", ondelete="CASCADE"), nullable=False)
    partition_key: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False)
    processed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class StockScreeningResult(Base):
    __tablename__ = "stock_screening_results"
    __table_args__ = (
        UniqueConstraint("screening_run_id", "security_key", name="uq_p3_result_run_sec"),
        Index("ix_p3_res_session_status", "scan_session", "outcome_status"),
        Index("ix_p3_res_run_rank", "screening_run_id", "rank"),
        Index("ix_p3_res_sec_session", "security_id", "scan_session"),
        CheckConstraint("fixed_weight_points_earned >= 0 AND fixed_weight_points_earned <= 100", name="ck_p3_score_range"),
        CheckConstraint("fixed_weight_points_available >= 0 AND fixed_weight_points_available <= 100", name="ck_p3_avail_range"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    screening_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("screening_runs.id", ondelete="CASCADE"), nullable=False)
    security_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=True)
    security_key: Mapped[str] = mapped_column(String(128), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    company_name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    exchange: Mapped[str] = mapped_column(String(16), default="NSE", nullable=False)
    series: Mapped[str] = mapped_column(String(16), default="EQ", nullable=False)
    index_memberships_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    scan_session: Mapped[date] = mapped_column(Date, nullable=False)

    outcome_status: Mapped[str] = mapped_column(String(32), nullable=False)
    primary_reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decision_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)

    # Exact Decimal score fields (never binary float for score sums!)
    fixed_weight_points_earned: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("0"), nullable=False)
    fixed_weight_points_available: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("0"), nullable=False)
    unknown_points: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("100"), nullable=False)
    score_coverage_pct: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("0"), nullable=False)
    provisional_score_points: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    provisional_score_available_points: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    final_score_out_of_100: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    score_status: Mapped[str] = mapped_column(String(32), default="PROVISIONAL_PHASE_3", nullable=False)
    score_band: Mapped[str | None] = mapped_column(String(32), nullable=True)

    # Ranking & comparability cohort
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rank_cohort_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rank_comparability_status: Mapped[str] = mapped_column(String(32), default="NOT_COMPARABLE", nullable=False)

    # Key filter/sorting indexed columns
    rs_excess_nifty_5d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    benchmark_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    benchmark_type: Mapped[str] = mapped_column(String(32), default="NONE", nullable=False)
    benchmark_is_proxy: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Structured evidence payloads
    hard_gate_summary_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    setup_filter_summary_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    benchmark_resolution_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    preliminary_risk_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    evidence_summary_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    # Lineage
    feature_snapshot_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("stock_daily_feature_snapshots.id"), nullable=True)
    phase1_snapshot_bundle_id: Mapped[str] = mapped_column(String(64), nullable=False)
    feature_set_version: Mapped[str] = mapped_column(String(32), default="2.0.0", nullable=False)
    model_version: Mapped[str] = mapped_column(String(32), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    calculated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class StockScreeningScoreComponent(Base):
    __tablename__ = "stock_screening_score_components"
    __table_args__ = (
        UniqueConstraint("screening_result_id", "category_code", "component_code", name="uq_p3_score_comp"),
        Index("ix_p3_comp_result", "screening_result_id"),
        CheckConstraint("awarded_points IS NULL OR (awarded_points >= 0 AND awarded_points <= max_points)", name="ck_p3_comp_pts"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    screening_result_id: Mapped[str] = mapped_column(String(64), ForeignKey("stock_screening_results.id", ondelete="CASCADE"), nullable=False)
    category_code: Mapped[str] = mapped_column(String(48), nullable=False)
    component_code: Mapped[str] = mapped_column(String(64), nullable=False)
    max_points: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    awarded_points: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    available_points: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    unknown_points: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    input_value_json: Mapped[str] = mapped_column(Text, default="null", nullable=False)
    threshold_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    feature_snapshot_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    component_status: Mapped[str] = mapped_column(String(24), nullable=False)
    explanation_template_code: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    method_version: Mapped[str] = mapped_column(String(32), default="3.0.0", nullable=False)


class StockScreeningReason(Base):
    __tablename__ = "stock_screening_reasons"
    __table_args__ = (
        UniqueConstraint("screening_result_id", "reason_code", "source_feature", name="uq_p3_reason_dedup"),
        Index("ix_p3_reason_code_sev", "reason_code", "severity"),
        Index("ix_p3_reason_result", "screening_result_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    screening_result_id: Mapped[str] = mapped_column(String(64), ForeignKey("stock_screening_results.id", ondelete="CASCADE"), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    observed_value_json: Mapped[str] = mapped_column(Text, default="null", nullable=False)
    threshold_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    source_feature: Mapped[str] = mapped_column(String(80), nullable=False)
    source_snapshot_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    blocking: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reconsider_when: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ScreeningRankSnapshot(Base):
    __tablename__ = "screening_rank_snapshots"
    __table_args__ = (
        UniqueConstraint("screening_run_id", "rank_cohort_id", "security_key", name="uq_p3_rank_snap"),
        Index("ix_p3_rank_lookup", "screening_run_id", "rank_cohort_id", "rank"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    screening_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("screening_runs.id", ondelete="CASCADE"), nullable=False)
    rank_cohort_id: Mapped[str] = mapped_column(String(64), nullable=False)
    security_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=True)
    security_key: Mapped[str] = mapped_column(String(128), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    rank_score_points: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    rank_available_points: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    rank_method: Mapped[str] = mapped_column(String(48), default="PROVISIONAL_FIXED_WEIGHT_V3", nullable=False)
    tie_break_evidence_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
