"""SQLAlchemy ORM Persistence Models for Phase 2 Market Intelligence & Stock Feature Engine.

Migration v6 (`006_phase2_market_features_tables`).
Follows Section 17 persistence contracts:
- Immutable run-linked snapshots with version & data revision tracking.
- High-precision Numeric(18, 8) for ratios/returns/indicators and Numeric(14, 4) for prices.
- Foreign keys to canonical Phase 1 `nse_swing_instruments` and `feature_calculation_runs`.
- Unique constraints prevent duplicate active snapshots for the same key/version/revision.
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


class FeatureDefinitionRegistry(Base):
    __tablename__ = "feature_definition_registry"
    __table_args__ = (
        UniqueConstraint("feature_id", "formula_version", name="uq_p2_feature_def_ver"),
        Index("ix_p2_feature_def_cat", "category", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    feature_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(48), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    unit: Mapped[str] = mapped_column(String(32), nullable=False)
    value_type: Mapped[str] = mapped_column(String(32), nullable=False)
    lookback_period: Mapped[str | None] = mapped_column(String(48), nullable=True)
    required_inputs_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    formula: Mapped[str] = mapped_column(Text, nullable=False)
    formula_version: Mapped[str] = mapped_column(String(32), nullable=False)
    feature_set_version: Mapped[str] = mapped_column(String(32), nullable=False)
    warmup_rule: Mapped[str] = mapped_column(String(160), nullable=False)
    source_dependencies_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    applicability: Mapped[str] = mapped_column(String(48), nullable=False)  # STOCK | INDEX | MARKET | BOTH
    is_intraday: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    downstream_usage: Mapped[str] = mapped_column(String(64), default="INSIGHT_AND_SCREENING", nullable=False)
    missing_data_semantics: Mapped[str] = mapped_column(String(160), default="NULL_WITH_EXPLICIT_STATUS", nullable=False)
    config_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    default_value_json: Mapped[str] = mapped_column(Text, default="null", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class FeatureCalculationRun(Base):
    __tablename__ = "feature_calculation_runs"
    __table_args__ = (
        Index("ix_p2_calc_runs_session", "session_date", "feature_set_version", "created_at"),
        Index("ix_p2_calc_runs_status", "status", "session_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    run_type: Mapped[str] = mapped_column(String(32), default="DAILY_EOD", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="QUEUED", nullable=False)
    feature_set_version: Mapped[str] = mapped_column(String(32), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    code_release: Mapped[str | None] = mapped_column(String(64), nullable=True)
    data_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    data_mode: Mapped[str] = mapped_column(String(32), default="LIVE_OFFICIAL", nullable=False)
    source_watermarks_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    phase1_ingestion_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    input_row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    expected_securities: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    processed_securities: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    complete_securities: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    incomplete_securities: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_securities: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    expected_indices: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    processed_indices: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    coverage_summary_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    alerts_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    metrics_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_run_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("feature_calculation_runs.id"), nullable=True)
    replay_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class FeatureRunCheckpoint(Base):
    __tablename__ = "feature_run_checkpoints"
    __table_args__ = (
        UniqueConstraint("run_id", "stage", "partition_key", name="uq_p2_run_ckpt"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("feature_calculation_runs.id", ondelete="CASCADE"), nullable=False)
    stage: Mapped[str] = mapped_column(String(48), nullable=False)
    partition_key: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False)
    processed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class StockDailyFeatureSnapshot(Base):
    __tablename__ = "stock_daily_feature_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "security_key",
            "session_date",
            "feature_set_version",
            "data_revision",
            name="uq_p2_stock_feat_snap",
        ),
        Index("ix_p2_stock_feat_session_sec", "session_date", "security_id"),
        Index("ix_p2_stock_feat_sec_desc", "security_id", "session_date"),
        Index("ix_p2_stock_feat_ver_session", "feature_set_version", "session_date"),
        Index("ix_p2_stock_feat_run", "calculation_run_id"),
        Index("ix_p2_stock_feat_bench", "benchmark_code", "session_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    calculation_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("feature_calculation_runs.id", ondelete="CASCADE"), nullable=False)
    security_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=True)
    security_key: Mapped[str] = mapped_column(String(128), nullable=False)  # instrument_id or UNRESOLVED:SYM:ISIN
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    exchange: Mapped[str] = mapped_column(String(16), default="NSE", nullable=False)
    series: Mapped[str] = mapped_column(String(16), default="EQ", nullable=False)
    isin: Mapped[str | None] = mapped_column(String(24), nullable=True)
    index_memberships_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    industry: Mapped[str | None] = mapped_column(String(128), nullable=True)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    feature_set_version: Mapped[str] = mapped_column(String(32), nullable=False)
    data_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Price basis & provenance
    price_basis: Mapped[str] = mapped_column(String(32), default="RAW_UNADJUSTED", nullable=False)
    adjustment_factor_version: Mapped[str | None] = mapped_column(String(48), nullable=True)
    source_watermark_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    history_sessions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    raw_close: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    adjusted_close: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    last_open: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    last_high: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    last_low: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    last_volume: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    tick_size: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)

    # Returns (adjusted analytical)
    return_1d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    return_3d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    return_5d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    return_10d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    return_20d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    raw_returns_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    # Supporting Momentum (RSI, MACD, ROC, OBV)
    rsi_14: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    macd_line: Mapped[Decimal | None] = mapped_column(Numeric(16, 6), nullable=True)
    macd_signal: Mapped[Decimal | None] = mapped_column(Numeric(16, 6), nullable=True)
    macd_histogram: Mapped[Decimal | None] = mapped_column(Numeric(16, 6), nullable=True)
    roc_5: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    roc_10: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    roc_20: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    obv: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    obv_slope_5d: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    obv_direction_5d: Mapped[str | None] = mapped_column(String(16), nullable=True)

    # Moving averages & slopes
    ema_9: Mapped[Decimal | None] = mapped_column(Numeric(16, 6), nullable=True)
    ema_20: Mapped[Decimal | None] = mapped_column(Numeric(16, 6), nullable=True)
    ema_50: Mapped[Decimal | None] = mapped_column(Numeric(16, 6), nullable=True)
    sma_200: Mapped[Decimal | None] = mapped_column(Numeric(16, 6), nullable=True)
    ema20_slope_1: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    ema20_slope_3: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    ema20_slope_5: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    ema50_slope_5: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    ema20_rising_5d: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    close_above_ema9: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    close_above_ema20: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    close_above_ema50: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    close_above_sma200: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ema9_above_ema20: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ema20_above_ema50: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ema50_above_sma200: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    # Benchmark & Relative Strength
    benchmark_type: Mapped[str] = mapped_column(String(32), default="NONE", nullable=False)
    benchmark_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    benchmark_peer_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    benchmark_resolution_reason: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    benchmark_is_proxy: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    rs_excess_nifty_1d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_excess_nifty_3d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_excess_nifty_5d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_excess_nifty_10d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_excess_nifty_20d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_ratio_nifty: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_ratio_nifty_change_5d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_ratio_nifty_slope_5d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    benchmark_return_5d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_excess_benchmark_1d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_excess_benchmark_3d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_excess_benchmark_5d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_excess_benchmark_10d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_excess_benchmark_20d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_ratio_benchmark: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_ratio_benchmark_change_5d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    benchmark_returns_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    # Price structure (non-overlapping 5-session HH/HL; NO candlestick patterns)
    price_structure_state: Mapped[str] = mapped_column(String(32), default="INSUFFICIENT_HISTORY", nullable=False)
    higher_high: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    higher_low: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    price_structure_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    # Breakout references & state
    breakout_type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    breakout_state: Mapped[str] = mapped_column(String(48), default="DATA_INCOMPLETE", nullable=False)
    breakout_reference_level: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    breakout_distance_pct: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    prior_20d_high: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    prior_50d_high: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    prior_252d_high: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    prior_20d_low: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    prior_50d_low: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    prior_252d_low: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    failed_breakout_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    breakout_details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    # Volume participation
    prior_20d_vol_mean: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    prior_20d_vol_median: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    prior_60d_vol_mean: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    volume_ratio_20d_mean: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    volume_ratio_20d_median: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    volume_band: Mapped[str] = mapped_column(String(16), default="UNKNOWN", nullable=False)
    median_traded_value_20d_inr: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    close_location: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)

    # Delivery participation
    delivery_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    delivery_pct_calculated: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    delivery_prior_20d_median_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    delivery_prior_60d_median_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    delivery_ratio_20d: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    delivery_delta_20d_pp: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    delivery_qty_ratio_20d: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    delivery_state: Mapped[str] = mapped_column(String(32), default="MISSING_OFFICIAL_DELIVERY", nullable=False)
    delivery_details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    # Completeness, field-level statuses & warnings
    overall_status: Mapped[str] = mapped_column(String(32), default="INSUFFICIENT_HISTORY", nullable=False)
    feature_coverage_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    feature_status_map_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    quality_warnings_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class IndexDailyFeatureSnapshot(Base):
    __tablename__ = "index_daily_feature_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "index_code",
            "session_date",
            "feature_set_version",
            "data_revision",
            name="uq_p2_idx_feat_snap",
        ),
        Index("ix_p2_idx_feat_session", "session_date", "index_code"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    calculation_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("feature_calculation_runs.id", ondelete="CASCADE"), nullable=False)
    index_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("nse_swing_index_definitions.id"), nullable=True)
    index_code: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    index_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    feature_set_version: Mapped[str] = mapped_column(String(32), nullable=False)
    data_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    price_basis: Mapped[str] = mapped_column(String(32), default="RAW_UNADJUSTED", nullable=False)
    history_sessions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    close: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    return_1d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    return_3d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    return_5d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    return_10d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    return_20d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    ema_9: Mapped[Decimal | None] = mapped_column(Numeric(16, 6), nullable=True)
    ema_20: Mapped[Decimal | None] = mapped_column(Numeric(16, 6), nullable=True)
    ema_50: Mapped[Decimal | None] = mapped_column(Numeric(16, 6), nullable=True)
    sma_200: Mapped[Decimal | None] = mapped_column(Numeric(16, 6), nullable=True)
    ema20_slope_1: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    ema20_slope_3: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    ema20_slope_5: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    ema20_rising_5d: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    close_above_ema20: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    close_above_ema50: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    close_above_sma200: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ema20_above_ema50: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reclaimed_ema20: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    prior_20d_high: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    prior_20d_low: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    prior_50d_high: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    prior_50d_low: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    prior_252d_high: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    prior_252d_low: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    rs_vs_nifty_5d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    rs_vs_nifty_status: Mapped[str] = mapped_column(String(32), default="AVAILABLE", nullable=False)
    overall_status: Mapped[str] = mapped_column(String(32), default="COMPLETE", nullable=False)
    feature_coverage_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    feature_status_map_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    quality_warnings_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MarketBreadthSnapshot(Base):
    __tablename__ = "market_breadth_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "scope",
            "index_code_key",
            "session_date",
            "feature_set_version",
            "data_revision",
            name="uq_p2_breadth_snap",
        ),
        Index("ix_p2_breadth_session", "session_date", "scope"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    calculation_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("feature_calculation_runs.id", ondelete="CASCADE"), nullable=False)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)  # SELECTED_UNIVERSE | INDEX_MEMBERSHIP
    index_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    index_code_key: Mapped[str] = mapped_column(String(48), default="ALL", nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    feature_set_version: Mapped[str] = mapped_column(String(32), nullable=False)
    data_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    expected_constituent_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    valid_constituent_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    excluded_or_missing_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    coverage_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    breadth_status: Mapped[str] = mapped_column(String(24), default="AVAILABLE", nullable=False)

    advances: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    declines: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unchanged: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    advance_decline_ratio: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    ad_ratio_status: Mapped[str] = mapped_column(String(32), default="AVAILABLE", nullable=False)

    above_ema20_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pct_above_ema20: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    above_rising_ema20_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pct_above_rising_ema20: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    above_ema50_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pct_above_ema50: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)

    new_20d_high_close_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    new_20d_low_close_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    new_52w_high_close_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    new_52w_low_close_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    new_52w_eligible_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    equal_weight_return_1d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    equal_weight_return_3d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    equal_weight_return_5d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    breadth_change_1d_pp: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    breadth_change_3d_pp: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    breadth_change_5d_pp: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MarketRegimeSnapshot(Base):
    __tablename__ = "market_regime_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "session_date",
            "feature_set_version",
            "data_revision",
            name="uq_p2_regime_snap",
        ),
        Index("ix_p2_regime_session", "session_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    calculation_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("feature_calculation_runs.id", ondelete="CASCADE"), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    feature_set_version: Mapped[str] = mapped_column(String(32), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    data_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    regime: Mapped[str] = mapped_column(String(32), nullable=False)
    boolean_tests_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    input_values_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    missing_inputs_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    evidence_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    market_insight_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    classified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PeerBasketSnapshot(Base):
    __tablename__ = "peer_basket_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "basket_key",
            "session_date",
            "feature_set_version",
            "data_revision",
            name="uq_p2_peer_basket_snap",
        ),
        Index("ix_p2_peer_basket_session", "session_date", "industry_key"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    calculation_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("feature_calculation_runs.id", ondelete="CASCADE"), nullable=False)
    basket_key: Mapped[str] = mapped_column(String(160), nullable=False)  # PEER_BASKET:<INDUSTRY>[:EXCL:<SYM>]
    industry_key: Mapped[str] = mapped_column(String(128), nullable=False)
    industry_display: Mapped[str] = mapped_column(String(128), nullable=False)
    excluded_security_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    feature_set_version: Mapped[str] = mapped_column(String(32), nullable=False)
    data_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    member_security_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    valid_member_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    return_1d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    return_3d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    return_5d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    return_10d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    return_20d: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    pct_peers_above_rising_ema20: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    basket_above_rising_ema20: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    basket_above_ema50: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    status_map_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    source_watermark_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    formula_version: Mapped[str] = mapped_column(String(32), default="peer_basket_v2.0.0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class StockIntradayFeatureSnapshot(Base):
    __tablename__ = "stock_intraday_feature_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "security_key",
            "session_date",
            "snapshot_timestamp",
            "interval",
            "feature_set_version",
            name="uq_p2_intraday_feat_snap",
        ),
        Index("ix_p2_intraday_sec_session", "security_id", "session_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    calculation_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("feature_calculation_runs.id", ondelete="CASCADE"), nullable=False)
    security_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=True)
    security_key: Mapped[str] = mapped_column(String(128), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    snapshot_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    interval: Mapped[str] = mapped_column(String(16), default="15m", nullable=False)
    feature_set_version: Mapped[str] = mapped_column(String(32), nullable=False)

    data_status: Mapped[str] = mapped_column(String(48), nullable=False)
    vwap_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    vwap_method: Mapped[str] = mapped_column(String(32), default="UNAVAILABLE", nullable=False)
    last_bar_close: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    close_above_vwap: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    distance_from_vwap_pct: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)

    orb_status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False)
    orb_high: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    orb_low: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    orb_midpoint: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    close_above_orb_high: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    tod_bucket: Mapped[str | None] = mapped_column(String(16), nullable=True)
    tod_bucket_volume: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    tod_baseline_mean_volume: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    tod_baseline_sessions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    intraday_rvol_bucket: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)

    source_bar_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    quality_notes_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class SupportResistanceReferenceLevel(Base):
    __tablename__ = "support_resistance_reference_levels"
    __table_args__ = (
        Index("ix_p2_sr_levels_sec_session", "security_id", "session_date"),
        Index("ix_p2_sr_levels_run", "calculation_run_id", "security_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    calculation_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("feature_calculation_runs.id", ondelete="CASCADE"), nullable=False)
    security_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=True)
    security_key: Mapped[str] = mapped_column(String(128), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    feature_set_version: Mapped[str] = mapped_column(String(32), nullable=False)
    data_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    level_type: Mapped[str] = mapped_column(String(48), nullable=False)
    raw_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    adjusted_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    source_window: Mapped[str] = mapped_column(String(64), nullable=False)
    reference_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    known_from_session: Mapped[date | None] = mapped_column(Date, nullable=True)
    calculation_method: Mapped[str] = mapped_column(String(128), nullable=False)
    formula_version: Mapped[str] = mapped_column(String(32), default="sr_levels_v2.0.0", nullable=False)
    price_basis: Mapped[str] = mapped_column(String(32), default="RAW_UNADJUSTED", nullable=False)
    source_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    distance_inr: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    distance_pct: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    role: Mapped[str] = mapped_column(String(48), default="CONTEXT_ONLY", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="AVAILABLE", nullable=False)


class FeatureQualityLedger(Base):
    __tablename__ = "feature_quality_ledger"
    __table_args__ = (
        Index("ix_p2_quality_ledger_run", "calculation_run_id", "feature_group"),
        Index("ix_p2_quality_ledger_sec", "security_id", "session_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    calculation_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("feature_calculation_runs.id", ondelete="CASCADE"), nullable=False)
    security_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=True)
    security_key: Mapped[str] = mapped_column(String(128), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    feature_group: Mapped[str] = mapped_column(String(48), nullable=False)
    required_input_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    available_input_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    missing_fields_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    warmup_limitation: Mapped[str | None] = mapped_column(String(128), nullable=True)
    action_adjustment_warning: Mapped[str | None] = mapped_column(String(128), nullable=True)
    calculation_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_valid_snapshot_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
