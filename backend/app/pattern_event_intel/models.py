"""SQLAlchemy 2.0 ORM models for Migration v14: Chart Pattern Intelligence & Stock Event-Response Learning."""
from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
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


class IntelPatternCatalogue(Base):
    """All 72 source chart-pattern catalogue entries with canonical IDs & alias mapping."""

    __tablename__ = "intel_pattern_catalogue"
    __table_args__ = (
        UniqueConstraint("source_pattern_id", name="uq_intel_pat_cat_source_id"),
        Index("ix_intel_pat_cat_canonical", "canonical_pattern_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_pattern_id: Mapped[int] = mapped_column(Integer, nullable=False)
    pattern_name: Mapped[str] = mapped_column(String(160), nullable=False)
    pattern_family: Mapped[str] = mapped_column(String(40), nullable=False)
    canonical_pattern_key: Mapped[str] = mapped_column(String(120), nullable=False)
    recommended_timeframes: Mapped[str] = mapped_column(String(200), nullable=False)
    eligible_timeframes_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    role_in_5_session_system: Mapped[str] = mapped_column(String(64), nullable=False)
    direction_bias: Mapped[str] = mapped_column(String(24), default="NEUTRAL", nullable=False)
    entry_allowed_standalone: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    aliases_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    implementation_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    catalogue_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class IntelEventCatalogue(Base):
    """All 412 source stock-event catalogue entries across 13 groups preserving source IDs."""

    __tablename__ = "intel_event_catalogue"
    __table_args__ = (
        UniqueConstraint("source_event_id", name="uq_intel_ev_cat_source_id"),
        Index("ix_intel_ev_cat_canonical", "canonical_event_key"),
        Index("ix_intel_ev_cat_group", "source_event_group"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_event_id: Mapped[int] = mapped_column(Integer, nullable=False)
    source_event_group: Mapped[str] = mapped_column(String(120), nullable=False)
    source_event_type: Mapped[str] = mapped_column(String(180), nullable=False)
    canonical_event_key: Mapped[str] = mapped_column(String(120), nullable=False)
    default_attention_tier: Mapped[str] = mapped_column(String(48), nullable=False)
    event_study_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    aliases_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    catalogue_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class IntelModelVersion(Base):
    """Immutable versioned batch learning / detector build registry."""

    __tablename__ = "intel_model_versions"
    __table_args__ = (
        UniqueConstraint("model_key", "version", "config_hash", name="uq_intel_model_ver_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    model_key: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pattern_catalogue_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    event_catalogue_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    train_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    train_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    holdout_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    holdout_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE", nullable=False)
    metrics_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ChartPatternDetection(Base):
    """Persisted deterministic multi-timeframe chart-pattern detection (zero look-ahead)."""

    __tablename__ = "chart_pattern_detections"
    __table_args__ = (
        UniqueConstraint(
            "source_scan_id",
            "symbol",
            "timeframe",
            "pattern_id",
            "formation_ended_at",
            name="uq_chart_pat_det_idempotent",
        ),
        Index("ix_chart_pat_det_sym_scan_tf", "symbol", "source_scan_id", "timeframe"),
        Index("ix_chart_pat_det_scan_state", "source_scan_id", "state"),
    )

    pattern_detection_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    instrument_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    isin: Mapped[str | None] = mapped_column(String(24), nullable=True)
    index_memberships_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    source_scan_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    as_of_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)  # 1W | 1D | 1H | 15M
    pattern_id: Mapped[str] = mapped_column(String(120), nullable=False)
    source_pattern_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    pattern_name: Mapped[str] = mapped_column(String(160), nullable=False)
    pattern_family: Mapped[str] = mapped_column(String(40), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    direction: Mapped[str] = mapped_column(String(20), nullable=False)  # BULLISH | BEARISH | NEUTRAL | MIXED
    policy_role: Mapped[str] = mapped_column(String(64), nullable=False)
    trade_eligibility_impact: Mapped[str] = mapped_column(String(48), nullable=False)
    evidence_grade: Mapped[str] = mapped_column(String(20), nullable=False)  # A | B | C | INSUFFICIENT
    quality_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    formation_started_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    formation_ended_at: Mapped[str] = mapped_column(String(40), nullable=False)
    detected_at: Mapped[str] = mapped_column(String(40), nullable=False)
    confirmed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    confirmed_on_detection_bar: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    volume_confirmed: Mapped[float | None] = mapped_column(Float, nullable=True)
    failed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    expired_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    target_hit_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status_history_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    trigger_level: Mapped[float | None] = mapped_column(Float, nullable=True)
    invalidation_level: Mapped[float | None] = mapped_column(Float, nullable=True)
    measured_target: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    benchmark_aligned: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    overlap_cluster_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_primary_in_cluster: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    aliases_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    pivots_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    overlay_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    tolerances_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    explanation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    contradictions_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    dq_flags_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    algo_version: Mapped[str] = mapped_column(String(32), default="3.0.0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ChartPatternStateTransition(Base):
    """Append-only state transition audit log for chart patterns."""

    __tablename__ = "chart_pattern_state_transitions"
    __table_args__ = (
        Index("ix_chart_pat_trans_det", "pattern_detection_id", "changed_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    pattern_detection_id: Mapped[str] = mapped_column(String(36), nullable=False)
    prior_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_state: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ChartPatternOutcome(Base):
    """Realized forward +1/+3/+5 NSE session outcomes for historical pattern detections."""

    __tablename__ = "chart_pattern_outcomes"
    __table_args__ = (
        UniqueConstraint("symbol", "timeframe", "pattern_id", "detected_date", name="uq_chart_pat_outcome"),
        Index("ix_chart_pat_out_pat_sym", "pattern_id", "symbol"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    instrument_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    pattern_id: Mapped[str] = mapped_column(String(120), nullable=False)
    direction: Mapped[str] = mapped_column(String(20), nullable=False)
    detected_date: Mapped[date] = mapped_column(Date, nullable=False)
    entry_ref_price: Mapped[float] = mapped_column(Float, nullable=False)
    trigger_level: Mapped[float | None] = mapped_column(Float, nullable=True)
    invalidation_level: Mapped[float | None] = mapped_column(Float, nullable=True)
    measured_target: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_1d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_3d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_5d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mfe_5d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mae_5d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_before_stop: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    confirmed_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    entry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    trade_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    r_multiple: Mapped[float | None] = mapped_column(Float, nullable=True)
    mfe_trade_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mae_trade_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    time_stop_bars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    outcome_status: Mapped[str] = mapped_column(String(32), default="COMPLETE", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class StockEventRecord(Base):
    """Normalized, deduplicated stock event mapped to the 412-entry source catalogue."""

    __tablename__ = "stock_event_records"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_stock_ev_dedupe"),
        Index("ix_stock_ev_sym_t0", "symbol", "reaction_session_date"),
        Index("ix_stock_ev_sym_key_t0", "symbol", "canonical_event_key", "reaction_session_date"),
        Index("ix_stock_ev_cat_id", "source_event_id"),
    )

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    dedupe_key: Mapped[str] = mapped_column(String(96), nullable=False)
    instrument_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    isin: Mapped[str | None] = mapped_column(String(24), nullable=True)
    company_name: Mapped[str | None] = mapped_column(String(180), nullable=True)
    source_event_id: Mapped[int] = mapped_column(Integer, nullable=False)  # 1..412
    canonical_event_key: Mapped[str] = mapped_column(String(120), nullable=False)
    source_event_group: Mapped[str] = mapped_column(String(120), nullable=False)
    attention_tier: Mapped[str] = mapped_column(String(48), nullable=False)
    headline: Mapped[str] = mapped_column(Text, nullable=False)
    announcement_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    announcement_date: Mapped[date] = mapped_column(Date, nullable=False)
    reaction_session_date: Mapped[date] = mapped_column(Date, nullable=False)  # T0
    t0_alignment_rule: Mapped[str] = mapped_column(String(48), nullable=False)
    event_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    board_meeting_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    ex_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    record_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    book_closure_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    payment_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    financial_period: Mapped[str | None] = mapped_column(String(40), nullable=True)
    accounting_basis: Mapped[str | None] = mapped_column(String(32), nullable=True)
    surprise_status: Mapped[str] = mapped_column(String(32), default="SURPRISE_NOT_EVALUABLE", nullable=False)
    materiality_status: Mapped[str] = mapped_column(String(32), default="UNKNOWN", nullable=False)
    amount_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    amount_unit: Mapped[str | None] = mapped_column(String(24), nullable=True)
    event_status: Mapped[str] = mapped_column(String(32), default="ANNOUNCED", nullable=False)
    impact_direction: Mapped[str] = mapped_column(String(24), default="UNKNOWN", nullable=False)
    exposure_relation: Mapped[str] = mapped_column(String(40), default="DIRECT_ISSUER", nullable=False)
    cluster_id: Mapped[str] = mapped_column(String(64), nullable=False)
    overlap_flag: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source_code: Mapped[str] = mapped_column(String(64), nullable=False)
    primary_source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    extracted_facts_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    # v15 Integrity Audit fields
    event_anchor_type: Mapped[str] = mapped_column(String(32), default="ANNOUNCEMENT", nullable=False)
    timing_precision: Mapped[str] = mapped_column(String(32), default="EXACT_IST_TIMESTAMP", nullable=False)
    classification_confidence: Mapped[float] = mapped_column(Float, default=0.85, nullable=False)
    cash_dividend_per_share: Mapped[float | None] = mapped_column(Float, nullable=True)
    proxy_surprise_tier: Mapped[str] = mapped_column(String(40), default="NOT_APPLICABLE", nullable=False)
    is_forward_upcoming: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # v17 Track C Event Quality v3.2 fields
    event_nature: Mapped[str] = mapped_column(String(32), default="NEWS_OR_FILING_EVENT", nullable=False)
    classification_rule_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class StockEventSourceDocument(Base):
    """Append-only source document & amendment provenance linked to StockEventRecord."""

    __tablename__ = "stock_event_source_documents"
    __table_args__ = (
        UniqueConstraint("source_code", "source_external_id", "revision_number", name="uq_stock_ev_doc_rev"),
        Index("ix_stock_ev_doc_event", "event_id"),
    )

    doc_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    event_id: Mapped[str] = mapped_column(String(36), nullable=False)
    source_code: Mapped[str] = mapped_column(String(64), nullable=False)
    source_external_id: Mapped[str] = mapped_column(String(160), nullable=False)
    revision_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    publisher: Mapped[str] = mapped_column(String(120), default="NSE India", nullable=False)
    source_tier: Mapped[str] = mapped_column(String(16), default="A1", nullable=False)
    license_status: Mapped[str] = mapped_column(String(64), default="PUBLIC_NON_REDISTRIBUTABLE_PERSONAL_RESEARCH", nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    attachment_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)


class StockEventWindowObservation(Base):
    """Reproducible T-5..T+5 NSE trading session event-study observation per stock event."""

    __tablename__ = "stock_event_window_observations"
    __table_args__ = (
        UniqueConstraint("event_id", "study_version", name="uq_stock_ev_win_obs"),
        Index("ix_stock_ev_win_sym_key_t0", "symbol", "canonical_event_key", "reaction_session_date"),
    )

    observation_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    event_id: Mapped[str] = mapped_column(String(36), nullable=False)
    instrument_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    canonical_event_key: Mapped[str] = mapped_column(String(120), nullable=False)
    source_event_group: Mapped[str] = mapped_column(String(120), nullable=False)
    reaction_session_date: Mapped[date] = mapped_column(Date, nullable=False)
    study_version: Mapped[str] = mapped_column(String(24), default="1.0.0", nullable=False)
    study_status: Mapped[str] = mapped_column(String(32), nullable=False)  # COMPLETE | PENDING_FUTURE_SESSIONS | INSUFFICIENT_BARS
    pre_run_t5_t1_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    pre_run_abn_nifty_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    day0_gap_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    day0_intraday_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    day0_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    day0_abn_nifty_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    day0_abn_sector_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    day0_rel_vol_20d: Mapped[float | None] = mapped_column(Float, nullable=True)
    day0_delivery_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    day0_delivery_vs_med: Mapped[float | None] = mapped_column(Float, nullable=True)
    t1_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    t1_t3_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    t0_t5_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    t1_t5_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    t0_t5_abn_nifty_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    t0_t5_abn_sector_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    t1_t5_abn_nifty_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mfe_t5_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mae_t5_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    gap_held: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    gap_filled_within_3d: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    volume_expanded: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    delivery_expanded: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    market_regime: Mapped[str] = mapped_column(String(32), default="UNKNOWN", nullable=False)
    sector_benchmark_id: Mapped[str] = mapped_column(String(64), default="NIFTY_50", nullable=False)
    overlap_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    overlap_confounded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reaction_archetype: Mapped[str] = mapped_column(String(64), default="UNCLASSIFIED", nullable=False)
    sessions_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    # v15 Corporate-Action Total-Return & Proxy-Surprise Audit fields
    return_basis: Mapped[str] = mapped_column(String(48), default="SPLIT_BONUS_ADJUSTED_PRICE", nullable=False)
    cash_dividend_yield_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    proxy_surprise_tier: Mapped[str | None] = mapped_column(String(40), nullable=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class StockEventSignature(Base):
    """Hierarchical Stock / Sector / Universe historical event-reaction signature with shrinkage & FDR."""

    __tablename__ = "stock_event_signatures"
    __table_args__ = (
        UniqueConstraint("scope_level", "scope_key", "canonical_event_key", "horizon", "model_version", name="uq_stock_ev_sig"),
        Index("ix_stock_ev_sig_scope", "scope_level", "scope_key"),
    )

    signature_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    scope_level: Mapped[str] = mapped_column(String(20), nullable=False)  # STOCK | SECTOR | UNIVERSE
    scope_key: Mapped[str] = mapped_column(String(64), nullable=False)  # symbol | benchmark_id | ALL_501
    canonical_event_key: Mapped[str] = mapped_column(String(120), nullable=False)
    source_event_group: Mapped[str] = mapped_column(String(120), nullable=False)
    horizon: Mapped[str] = mapped_column(String(16), default="T0_T5", nullable=False)
    sample_n: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    clean_non_overlap_n: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    positive_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    negative_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    flat_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    hit_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    wilson_ci_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    wilson_ci_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    median_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mean_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    median_abn_nifty_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    median_abn_sector_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    iqr_low_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    iqr_high_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    worst_mae_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    best_mfe_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    vol_expansion_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    deliv_expansion_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    shrunk_hit_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    shrunk_abn_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    shrinkage_weight_stock: Mapped[float | None] = mapped_column(Float, nullable=True)
    p_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    fdr_q_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    oos_sample_n: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    oos_hit_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    oos_median_abn_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence_tier: Mapped[str] = mapped_column(String(32), nullable=False)
    dominant_archetype: Mapped[str] = mapped_column(String(64), default="UNCLASSIFIED", nullable=False)
    signal_classification: Mapped[str] = mapped_column(String(64), default="EVENT_REACTION_INCONSISTENT", nullable=False)
    lifecycle_status: Mapped[str] = mapped_column(String(24), default="CANDIDATE", nullable=False)
    regime_breakdown_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    source_event_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    fdr_eligible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    condition_bucket: Mapped[str] = mapped_column(String(48), default="ALL", nullable=False)
    model_version: Mapped[str] = mapped_column(String(32), default="3.0.0", nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class StockEventPatternCandidate(Base):
    """Adaptive unsupervised recurring price/event-response motif candidate (chronologically OOS tested)."""

    __tablename__ = "stock_event_pattern_candidates"
    __table_args__ = (
        UniqueConstraint("candidate_key", "model_version", name="uq_ev_pat_cand_key"),
    )

    candidate_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    candidate_key: Mapped[str] = mapped_column(String(80), nullable=False)
    motif_label: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    train_sample_n: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    train_hit_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    train_median_t5_abn_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    dispersion_mad_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    oos_sample_n: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    oos_hit_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    oos_median_t5_abn_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    promotion_status: Mapped[str] = mapped_column(String(24), default="CANDIDATE", nullable=False)  # CANDIDATE | VALIDATED | REJECTED
    centroid_profile_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    representative_event_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    top_event_keys_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    model_version: Mapped[str] = mapped_column(String(32), default="3.0.0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class StockEventSignal(Base):
    """Unified Signal Composer persisted output per (symbol, canonical scan_id) — all 501 stocks covered."""

    __tablename__ = "stock_event_signals"
    __table_args__ = (
        UniqueConstraint("source_scan_id", "symbol", name="uq_stock_ev_sig_scan_sym"),
        Index("ix_stock_ev_sig_scan_state", "source_scan_id", "composed_state"),
    )

    signal_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    instrument_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    source_scan_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    composed_state: Mapped[str] = mapped_column(String(40), nullable=False)
    pattern_coverage_status: Mapped[str] = mapped_column(String(32), nullable=False)
    event_coverage_status: Mapped[str] = mapped_column(String(32), nullable=False)
    primary_pattern_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    primary_pattern_timeframe: Mapped[str | None] = mapped_column(String(8), nullable=True)
    primary_event_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    primary_event_signal: Mapped[str | None] = mapped_column(String(64), nullable=True)
    timeframe_alignment_summary: Mapped[str] = mapped_column(String(120), default="NOT_EVALUABLE", nullable=False)
    next_timeframe_to_inspect: Mapped[str] = mapped_column(String(160), default="1D", nullable=False)
    supporting_evidence_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    contradicting_evidence_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    conflicts_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    invalidation_condition: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_on_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expected_move_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    confidence_label: Mapped[str] = mapped_column(String(32), default="DESCRIPTIVE_ONLY", nullable=False)
    promotion_checklist_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    missing_confirmations_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    upcoming_events_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    net_read_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    intraday_freshness_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    model_version: Mapped[str] = mapped_column(String(32), default="3.0.0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class IntelBackfillReconciliation(Base):
    """Auditable per-run source-to-canonical event reconciliation, 412/72 matrices & pattern edge stats."""

    __tablename__ = "intel_backfill_reconciliations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    source_scan_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    model_version: Mapped[str] = mapped_column(String(32), default="3.0.0", nullable=False)
    reconciliation_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    pattern_edge_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
