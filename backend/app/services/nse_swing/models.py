"""Dedicated SQLAlchemy ORM models for the NSE Index-Union Swing-Trading Engine.

All tables are prefixed `nse_swing_*` to ensure zero collision with existing Track B tables.
Canonical prices use fixed-precision Numeric(14, 4); share volumes use BigInteger.
Timestamps are stored in UTC (timezone-aware).
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any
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


# =============================================================================
# 1. Reference Data: Indices, Instruments, Snapshots, Constituents, Mappings
# =============================================================================


class NseSwingIndexDefinition(Base):
    __tablename__ = "nse_swing_index_definitions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    code: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    index_kind: Mapped[str] = mapped_column(String(24), nullable=False)  # BROAD_MARKET | SECTOR | THEMATIC | STRATEGY
    exchange: Mapped[str] = mapped_column(String(16), default="NSE", nullable=False)
    provider_instrument_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    csv_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    is_core: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    onboarded_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class NseSwingInstrument(Base):
    __tablename__ = "nse_swing_instruments"
    __table_args__ = (
        Index("ix_nse_swing_instr_isin", "isin"),
        Index("ix_nse_swing_instr_symbol_series", "exchange", "trading_symbol", "series"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    exchange: Mapped[str] = mapped_column(String(16), default="NSE", nullable=False)
    segment: Mapped[str] = mapped_column(String(24), default="NSE_EQ", nullable=False)
    trading_symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    source_symbol: Mapped[str | None] = mapped_column(String(64), nullable=True)
    company_name: Mapped[str] = mapped_column(String(256), nullable=False)
    isin: Mapped[str | None] = mapped_column(String(24), unique=True, nullable=True)
    series: Mapped[str] = mapped_column(String(16), default="EQ", nullable=False)
    instrument_type: Mapped[str] = mapped_column(String(24), default="EQ", nullable=False)
    security_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    industry: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider_instrument_key: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    exchange_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tick_size: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    lot_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    active_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    instrument_status: Mapped[str] = mapped_column(String(32), default="ACTIVE", nullable=False)
    last_master_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class NseSwingIndexSnapshot(Base):
    __tablename__ = "nse_swing_index_snapshots"
    __table_args__ = (
        UniqueConstraint("index_id", "source_checksum", "as_of_date", name="uq_nse_swing_idx_snap_dedup"),
        Index("ix_nse_swing_idx_snap_latest", "index_id", "observed_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    index_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_index_definitions.id"), nullable=False)
    as_of_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    source_name: Mapped[str] = mapped_column(String(64), nullable=False)
    source_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    source_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(32), nullable=False)
    row_count_received: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    row_count_accepted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    row_count_rejected: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="IMPORTED", nullable=False)  # IMPORTED|REVIEW_REQUIRED|FAILED
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    validation_summary: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    diff_summary_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    ingestion_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class NseSwingIndexConstituent(Base):
    __tablename__ = "nse_swing_index_constituents"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "source_symbol", "source_isin", name="uq_nse_swing_constituent_snap"),
        Index("ix_nse_swing_const_instr", "instrument_id"),
        Index("ix_nse_swing_const_idx", "index_id", "snapshot_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    snapshot_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_index_snapshots.id", ondelete="CASCADE"), nullable=False)
    index_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_index_definitions.id"), nullable=False)
    instrument_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=True)
    source_symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    source_company_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    source_isin: Mapped[str | None] = mapped_column(String(24), nullable=True)
    source_series: Mapped[str | None] = mapped_column(String(16), nullable=True)
    weight_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    industry: Mapped[str | None] = mapped_column(String(128), nullable=True)
    membership_resolution_status: Mapped[str] = mapped_column(String(32), default="RESOLVED", nullable=False)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_date_confidence: Mapped[str] = mapped_column(String(24), default="OBSERVED_ONLY", nullable=False)


class NseSwingProviderMapping(Base):
    __tablename__ = "nse_swing_provider_mappings"
    __table_args__ = (
        Index("ix_nse_swing_prov_map_lookup", "instrument_id", "provider", "mapping_status"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    instrument_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_instrument_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider_segment: Mapped[str | None] = mapped_column(String(32), nullable=True)
    provider_instrument_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    provider_symbol: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider_isin: Mapped[str | None] = mapped_column(String(24), nullable=True)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    mapping_status: Mapped[str] = mapped_column(String(24), default="VERIFIED", nullable=False)
    raw_master_version: Mapped[str | None] = mapped_column(String(64), nullable=True)


# =============================================================================
# 2. Market Data & Delivery Persistence
# =============================================================================


class NseSwingDailyStockBar(Base):
    __tablename__ = "nse_swing_daily_stock_bars"
    __table_args__ = (
        UniqueConstraint("instrument_id", "trade_date", "interval", "source_id", name="uq_nse_swing_stock_bar"),
        Index("ix_nse_swing_stock_bar_lookup", "instrument_id", "trade_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    interval: Mapped[str] = mapped_column(String(8), default="1d", nullable=False)
    open: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    high: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    low: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    close: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    adjusted_open: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    adjusted_high: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    adjusted_low: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    adjusted_close: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    volume: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    turnover: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    open_interest: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    adjustment_status: Mapped[str] = mapped_column(String(16), default="UNADJUSTED", nullable=False)
    source_id: Mapped[str] = mapped_column(String(48), nullable=False)
    source_as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    quality_status: Mapped[str] = mapped_column(String(24), default="VALID", nullable=False)
    quality_flags: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    raw_record_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    correction_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class NseSwingDailyIndexBar(Base):
    __tablename__ = "nse_swing_daily_index_bars"
    __table_args__ = (
        UniqueConstraint("index_id", "trade_date", "interval", "source_id", name="uq_nse_swing_index_bar"),
        Index("ix_nse_swing_index_bar_lookup", "index_id", "trade_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    index_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_index_definitions.id"), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    interval: Mapped[str] = mapped_column(String(8), default="1d", nullable=False)
    open: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    high: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    low: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    close: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    volume: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source_id: Mapped[str] = mapped_column(String(48), nullable=False)
    source_as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    quality_status: Mapped[str] = mapped_column(String(24), default="VALID", nullable=False)
    quality_flags: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    raw_record_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class NseSwingIntradayBar(Base):
    __tablename__ = "nse_swing_intraday_bars"
    __table_args__ = (
        UniqueConstraint("instrument_id", "interval", "bar_start", "source_id", name="uq_nse_swing_intraday_bar"),
        Index("ix_nse_swing_intraday_lookup", "instrument_id", "interval", "bar_start"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    interval: Mapped[str] = mapped_column(String(8), nullable=False)  # 15m | 1h
    bar_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    open: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    high: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    low: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    close: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    volume: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    traded_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    vwap: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    vwap_source: Mapped[str] = mapped_column(String(32), default="APPROXIMATE_BAR_VWAP", nullable=False)
    source_id: Mapped[str] = mapped_column(String(48), nullable=False)


class NseSwingDailyDelivery(Base):
    __tablename__ = "nse_swing_daily_delivery"
    __table_args__ = (
        UniqueConstraint("instrument_id", "trade_date", "source_id", name="uq_nse_swing_delivery"),
        Index("ix_nse_swing_delivery_lookup", "instrument_id", "trade_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    total_traded_quantity: Mapped[int] = mapped_column(BigInteger, nullable=False)
    deliverable_quantity: Mapped[int] = mapped_column(BigInteger, nullable=False)
    published_delivery_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    calculated_delivery_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    delivery_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    traded_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    vwap: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    number_of_trades: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    calculation_version: Mapped[str] = mapped_column(String(32), default="deliv_qty_div_trd_qty_v1", nullable=False)
    source_id: Mapped[str] = mapped_column(String(48), nullable=False)
    source_as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    quality_status: Mapped[str] = mapped_column(String(24), default="VALID", nullable=False)
    quality_flags: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    raw_record_hash: Mapped[str] = mapped_column(String(64), nullable=False)


# =============================================================================
# 3. Corporate Events, Surveillance, Derivatives, Deals
# =============================================================================


class NseSwingCorporateEvent(Base):
    __tablename__ = "nse_swing_corporate_events"
    __table_args__ = (
        Index("ix_nse_swing_corp_evt_lookup", "instrument_id", "event_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    instrument_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)  # RESULTS|BOARD_MEETING|DIVIDEND|SPLIT|ORDER_WIN|REGULATORY|OTHER
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    sentiment: Mapped[str] = mapped_column(String(16), default="unverified", nullable=False)  # positive|negative|mixed|unverified
    materiality: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)  # high|medium|low
    event_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    announced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_name: Mapped[str] = mapped_column(String(64), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    verification_status: Mapped[str] = mapped_column(String(24), default="EXCHANGE_FILING", nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.8, nullable=False)


class NseSwingSurveillanceDaily(Base):
    __tablename__ = "nse_swing_surveillance_daily"
    __table_args__ = (
        UniqueConstraint("instrument_id", "trade_date", name="uq_nse_swing_surv_daily"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    band_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_band_low: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    price_band_high: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    asm_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    gsm_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    esm_flag: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    trade_to_trade: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    periodic_call_auction: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    suspended: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    remarks: Mapped[str | None] = mapped_column(String(256), nullable=True)
    source_id: Mapped[str] = mapped_column(String(48), nullable=False)


class NseSwingDerivativesDaily(Base):
    __tablename__ = "nse_swing_derivatives_daily"
    __table_args__ = (
        UniqueConstraint("instrument_id", "trade_date", name="uq_nse_swing_deriv_daily"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    fno_applicable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    futures_close: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    spot_close: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    futures_oi: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    oi_change: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    futures_basis_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ban_flag: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    mwpl_utilization: Mapped[float | None] = mapped_column(Float, nullable=True)
    option_oi_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    source_id: Mapped[str] = mapped_column(String(48), nullable=False)


class NseSwingBulkBlockDeal(Base):
    __tablename__ = "nse_swing_bulk_block_deals"
    __table_args__ = (
        Index("ix_nse_swing_deals_lookup", "instrument_id", "trade_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    instrument_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    buyer: Mapped[str | None] = mapped_column(String(256), nullable=True)
    seller: Mapped[str | None] = mapped_column(String(256), nullable=True)
    side: Mapped[str] = mapped_column(String(16), nullable=False)  # BUY | SELL
    quantity: Mapped[int] = mapped_column(BigInteger, nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    deal_type: Mapped[str] = mapped_column(String(16), nullable=False)  # BULK | BLOCK
    source_id: Mapped[str] = mapped_column(String(48), nullable=False)


# =============================================================================
# 4. Data Sources, Ingestion Runs, Checkpoints, Leases & Quality Events
# =============================================================================


class NseSwingSourceFile(Base):
    __tablename__ = "nse_swing_source_files"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    source_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    dataset: Mapped[str] = mapped_column(String(64), nullable=False)
    source_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    parser_version: Mapped[str] = mapped_column(String(32), nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    row_count_received: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    as_of_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="ACCEPTED", nullable=False)  # ACCEPTED|QUARANTINED|FAILED
    raw_ref: Mapped[str | None] = mapped_column(String(512), nullable=True)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)


class NseSwingIngestionRun(Base):
    __tablename__ = "nse_swing_ingestion_runs"
    __table_args__ = (
        Index("ix_nse_swing_ing_run_date", "target_trade_date", "run_type"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    run_type: Mapped[str] = mapped_column(String(32), nullable=False)  # INITIAL_BACKFILL|DAILY_INCREMENTAL|MASTER_REFRESH|MEMBERSHIP_REFRESH|MANUAL_REPAIR
    target_trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    window_sessions: Mapped[int] = mapped_column(Integer, default=250, nullable=False)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="QUEUED", nullable=False)  # QUEUED|RUNNING|WAITING_FOR_SOURCE|PARTIAL|COMPLETED|FAILED|CANCELLED
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_heartbeat: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    expected_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unresolved_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source_coverage_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)


class NseSwingIngestionTask(Base):
    __tablename__ = "nse_swing_ingestion_tasks"
    __table_args__ = (
        UniqueConstraint("run_id", "task_key", name="uq_nse_swing_ing_task"),
        Index("ix_nse_swing_ing_task_state", "run_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_ingestion_runs.id", ondelete="CASCADE"), nullable=False)
    task_key: Mapped[str] = mapped_column(String(128), nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    target_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False)  # PENDING|RUNNING|COMPLETED|FAILED|SKIPPED
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    lease_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class NseSwingSchedulerLease(Base):
    __tablename__ = "nse_swing_scheduler_leases"

    lease_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class NseSwingDataQualityEvent(Base):
    __tablename__ = "nse_swing_data_quality_events"
    __table_args__ = (
        Index("ix_nse_swing_dq_lookup", "trade_date", "quality_code", "severity"),
        Index("ix_nse_swing_dq_lifecycle", "lifecycle_status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    dataset: Mapped[str] = mapped_column(String(48), nullable=False)
    instrument_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    symbol: Mapped[str | None] = mapped_column(String(64), nullable=True)
    trade_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)  # INFO|WARNING|ERROR|CRITICAL
    quality_code: Mapped[str] = mapped_column(String(48), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    source_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    lifecycle_status: Mapped[str] = mapped_column(String(24), default="ACTIVE", nullable=False)  # ACTIVE|RESOLVED|SUPERSEDED|QUARANTINED|BLOCKING
    diagnostic_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    superseded_by_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# =============================================================================
# 5. Daily Scan Runs, Features, Stock Results, Rules, Plans, Paper Trades & Backtests
# =============================================================================


class NseSwingScanRun(Base):
    __tablename__ = "nse_swing_scan_runs"
    __table_args__ = (
        Index("ix_nse_swing_scan_date", "trade_date", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    data_mode: Mapped[str] = mapped_column(String(32), default="LIVE_OFFICIAL", nullable=False)  # LIVE_OFFICIAL | SYNTHETIC_FIXTURE
    status: Mapped[str] = mapped_column(String(24), default="QUEUED", nullable=False)  # QUEUED|RUNNING|COMPLETE|PARTIAL|PENDING_DATA|FAILED
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expected_instruments: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    processed_instruments: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_instruments: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    market_regime: Mapped[str | None] = mapped_column(String(32), nullable=True)
    market_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    market_report_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    source_health_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    state_counts_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class NseSwingScanCheckpoint(Base):
    __tablename__ = "nse_swing_scan_checkpoints"
    __table_args__ = (
        UniqueConstraint("run_id", "stage", "partition_key", name="uq_nse_swing_scan_ckpt"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_scan_runs.id", ondelete="CASCADE"), nullable=False)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    partition_key: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class NseSwingStockResult(Base):
    __tablename__ = "nse_swing_stock_results"
    __table_args__ = (
        UniqueConstraint("run_id", "instrument_id", name="uq_nse_swing_stock_res"),
        Index("ix_nse_swing_stock_res_state", "run_id", "state", "score"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_scan_runs.id", ondelete="CASCADE"), nullable=False)
    instrument_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    company_name: Mapped[str] = mapped_column(String(256), nullable=False)
    index_memberships_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    industry: Mapped[str | None] = mapped_column(String(128), nullable=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    raw_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    score_band: Mapped[str] = mapped_column(String(32), default="Ignore for now", nullable=False)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    primary_benchmark_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    benchmark_type: Mapped[str] = mapped_column(String(32), default="PARENT_INDEX_PROXY", nullable=False)  # SECTOR_INDEX|SYNTHETIC_PEER_BASKET|PARENT_INDEX_PROXY
    data_coverage_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    essential_data_complete: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    return_1d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    return_5d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    rs_vs_nifty_5d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    rs_vs_benchmark_5d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_ratio_20d: Mapped[float | None] = mapped_column(Float, nullable=True)
    delivery_ratio_20d: Mapped[float | None] = mapped_column(Float, nullable=True)
    breakout_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decision_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    score_breakdown_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    features_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    insight_report_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class NseSwingRuleResult(Base):
    __tablename__ = "nse_swing_rule_results"
    __table_args__ = (
        UniqueConstraint("run_id", "instrument_id", "rule_id", name="uq_nse_swing_rule_res"),
        Index("ix_nse_swing_rule_res_lookup", "run_id", "rule_id", "passed"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_scan_runs.id", ondelete="CASCADE"), nullable=False)
    instrument_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(24), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)  # PASS|WARNING|REJECT|BLOCK|DATA_INCOMPLETE
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    observed_value: Mapped[str | None] = mapped_column(String(128), nullable=True)
    threshold_value: Mapped[str | None] = mapped_column(String(128), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    source_refs_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    reconsider_when: Mapped[str] = mapped_column(Text, default="", nullable=False)


class NseSwingTradePlan(Base):
    __tablename__ = "nse_swing_trade_plans"
    __table_args__ = (
        UniqueConstraint("run_id", "instrument_id", name="uq_nse_swing_plan_run_instr"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_scan_runs.id", ondelete="CASCADE"), nullable=False)
    instrument_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    plan_state: Mapped[str] = mapped_column(String(32), default="CONDITIONAL_EOD_PLAN", nullable=False)  # CONDITIONAL_EOD_PLAN|ENTRY_READY|EXPIRED|CANCELLED|FILLED_PAPER
    breakout_type: Mapped[str] = mapped_column(String(32), nullable=False)
    breakout_level: Mapped[float] = mapped_column(Float, nullable=False)
    orb_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    orb_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    vwap_at_trigger: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_trigger: Mapped[float] = mapped_column(Float, nullable=False)
    planned_entry: Mapped[float] = mapped_column(Float, nullable=False)
    stop_price: Mapped[float] = mapped_column(Float, nullable=False)
    stop_source: Mapped[str] = mapped_column(String(48), nullable=False)
    stop_distance_pct: Mapped[float] = mapped_column(Float, nullable=False)
    target_1: Mapped[float] = mapped_column(Float, nullable=False)
    target_2: Mapped[float] = mapped_column(Float, nullable=False)
    next_overhead_ref: Mapped[float | None] = mapped_column(Float, nullable=True)
    planned_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    reference_capital: Mapped[float] = mapped_column(Float, nullable=False)
    risk_budget: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_costs: Mapped[float] = mapped_column(Float, nullable=False)
    gross_r: Mapped[float] = mapped_column(Float, nullable=False)
    realistic_r: Mapped[float] = mapped_column(Float, nullable=False)
    capital_used: Mapped[float] = mapped_column(Float, nullable=False)
    cash_remaining: Mapped[float] = mapped_column(Float, nullable=False)
    max_hold_date: Mapped[date] = mapped_column(Date, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    invalidation_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class NseSwingPaperTrade(Base):
    __tablename__ = "nse_swing_paper_trades"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    plan_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("nse_swing_trade_plans.id"), nullable=True)
    instrument_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    sector_benchmark: Mapped[str | None] = mapped_column(String(128), nullable=True)
    entry_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    qty: Mapped[int] = mapped_column(Integer, nullable=False)
    stop_price: Mapped[float] = mapped_column(Float, nullable=False)
    breakout_level: Mapped[float] = mapped_column(Float, nullable=False)
    target_1: Mapped[float] = mapped_column(Float, nullable=False)
    target_2: Mapped[float] = mapped_column(Float, nullable=False)
    max_hold_date: Mapped[date] = mapped_column(Date, nullable=False)
    risk_budget: Mapped[float] = mapped_column(Float, nullable=False)
    exit_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(48), nullable=True)
    gross_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    net_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    slippage: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    fees_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    holding_sessions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="OPEN", nullable=False)  # OPEN|CLOSED


class NseSwingBacktestRun(Base):
    __tablename__ = "nse_swing_backtest_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    strategy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    initial_capital: Mapped[float] = mapped_column(Float, nullable=False)
    ending_capital: Mapped[float] = mapped_column(Float, nullable=False)
    total_signals: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_trades: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    win_rate_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    expectancy_r: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    profit_factor: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    max_drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    gross_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    net_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    data_source_label: Mapped[str] = mapped_column(String(48), default="LIVE_OFFICIAL_HISTORY", nullable=False)
    report_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# =============================================================================
# MY SWING WORKSPACE (WATCHLIST, PAPER/EXTERNAL PORTFOLIO & STOP-LOSS ALERTS)
# =============================================================================


class NseSwingWatchlistItem(Base):
    __tablename__ = "nse_swing_watchlist_items"
    __table_args__ = (
        Index("ix_nse_swing_watchlist_status_pri", "status", "priority"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    instrument_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    company_name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    isin: Mapped[str | None] = mapped_column(String(32), nullable=True)
    index_memberships_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    scan_run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    research_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    detected_strategies_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    breakout_type: Mapped[str | None] = mapped_column(String(48), nullable=True)
    breakout_level: Mapped[float | None] = mapped_column(Float, nullable=True)
    intended_entry_trigger: Mapped[float | None] = mapped_column(Float, nullable=True)
    invalidation_level: Mapped[float | None] = mapped_column(Float, nullable=True)
    relevant_news_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    user_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    priority: Mapped[str] = mapped_column(String(16), default="MEDIUM", nullable=False)  # HIGH|MEDIUM|LOW
    alert_conditions_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="WATCHING", nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    expires_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class NseSwingPortfolioHolding(Base):
    __tablename__ = "nse_swing_portfolio_holdings"
    __table_args__ = (
        Index("ix_nse_swing_holding_status_sym", "status", "symbol"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    holding_type: Mapped[str] = mapped_column(String(48), nullable=False)  # PAPER_POSITION|MANUALLY_RECORDED_EXTERNAL_HOLDING
    paper_trade_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    instrument_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    company_name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    isin: Mapped[str | None] = mapped_column(String(32), nullable=True)
    index_memberships_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    sector_benchmark: Mapped[str | None] = mapped_column(String(128), nullable=True)
    scan_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    research_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    strategy_thesis: Mapped[str] = mapped_column(Text, default="", nullable=False)
    breakout_type: Mapped[str | None] = mapped_column(String(48), nullable=True)
    breakout_level: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    initial_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    remaining_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_charges_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    exit_charges_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    structural_stop: Mapped[float] = mapped_column(Float, nullable=False)
    original_structural_stop: Mapped[float] = mapped_column(Float, nullable=False)
    target_1: Mapped[float] = mapped_column(Float, nullable=False)
    target_2: Mapped[float] = mapped_column(Float, nullable=False)
    max_hold_date: Mapped[date] = mapped_column(Date, nullable=False)
    planned_risk_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="OPEN", nullable=False)  # OPEN|PARTIALLY_CLOSED|CLOSED|STOPPED_OUT|TIME_EXITED
    thesis_invalidated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    realized_gross_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    realized_net_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class NseSwingPortfolioEvent(Base):
    __tablename__ = "nse_swing_portfolio_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    holding_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_portfolio_holdings.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)  # OPEN|ADD|PARTIAL_EXIT|FULL_EXIT|STOP_UPDATE|THESIS_INVALIDATED
    event_date: Mapped[date] = mapped_column(Date, nullable=False)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    qty: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    charges_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    realized_pnl_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    metadata_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


class NseSwingWorkspaceAlert(Base):
    __tablename__ = "nse_swing_workspace_alerts"
    __table_args__ = (
        Index("ix_nse_swing_ws_alert_status_sev", "status", "severity", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    dedupe_key: Mapped[str] = mapped_column(String(192), unique=True, nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(24), nullable=False)  # HOLDING|WATCHLIST|SYSTEM
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    symbol: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    alert_type: Mapped[str] = mapped_column(String(48), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)  # URGENT|WARNING|INFO
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    reference_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    trigger_level: Mapped[float | None] = mapped_column(Float, nullable=True)
    feed_source: Mapped[str] = mapped_column(String(64), default="EOD_FALLBACK", nullable=False)
    feed_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE", nullable=False)  # ACTIVE|ACKNOWLEDGED|RESOLVED
    delivery_channels_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
