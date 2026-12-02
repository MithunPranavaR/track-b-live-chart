"""Dedicated SQLAlchemy ORM Models for Phase 4 News, Catalysts, F&O & Complete Stock Research (Migration v8).

All 19 tables are additive and preserve all existing Track B and Phase 1–3 tables untouched.
Monetary/score fields strictly use Numeric/Decimal. Raw external files are referenced by checksum/URI only.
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


# =============================================================================
# 1. Source Registry & Fetch Runs (Section 13.1)
# =============================================================================


class ResearchSourceRegistry(Base):
    __tablename__ = "research_source_registry"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    source_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    source_name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_tier: Mapped[str] = mapped_column(String(8), nullable=False)  # A1 | A2 | A3 | B | C
    source_owner: Mapped[str] = mapped_column(String(128), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    official_base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    access_method: Mapped[str] = mapped_column(String(64), nullable=False)
    license_status: Mapped[str] = mapped_column(String(64), nullable=False)
    redistribution_allowed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    freshness_sla_minutes: Mapped[int] = mapped_column(Integer, default=180, nullable=False)
    rate_limit_rps: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    required_for_clearance: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    coverage_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    config_version: Mapped[str] = mapped_column(String(32), default="4.0.0", nullable=False)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class ResearchSourceFetchRun(Base):
    __tablename__ = "research_source_fetch_runs"
    __table_args__ = (
        Index("ix_res_fetch_source_started", "source_code", "fetch_started_at"),
        Index("ix_res_fetch_session", "session_date", "source_code"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    source_code: Mapped[str] = mapped_column(String(64), ForeignKey("research_source_registry.source_code"), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)  # COMPLETE | PARTIAL | NOT_CONFIGURED | STALE | SOURCE_MISSING | PARSE_FAILED | LICENSE_BLOCKED
    fetch_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    fetch_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expected_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    received_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    quarantined_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    parser_version: Mapped[str] = mapped_column(String(32), default="p4-parser-v1", nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    redacted_error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    coverage_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    is_complete: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_revised: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    raw_archive_ref: Mapped[str | None] = mapped_column(String(512), nullable=True)


# =============================================================================
# 2. Raw Source Items, Canonical Event Clusters, Evidence & Revisions (13.2)
# =============================================================================


class ResearchSourceItem(Base):
    __tablename__ = "research_source_items"
    __table_args__ = (
        UniqueConstraint("source_code", "source_external_id", "source_revision", name="uq_res_src_item_ext"),
        Index("ix_res_src_item_sec_pub", "security_id", "exchange_broadcast_at"),
        Index("ix_res_src_item_hash", "raw_content_hash"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    source_code: Mapped[str] = mapped_column(String(64), ForeignKey("research_source_registry.source_code"), nullable=False)
    fetch_run_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("research_source_fetch_runs.id"), nullable=True)
    source_external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    source_tier: Mapped[str] = mapped_column(String(8), nullable=False)
    security_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=True)
    symbol: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    isin: Mapped[str | None] = mapped_column(String(24), nullable=True)
    entity_resolution_status: Mapped[str] = mapped_column(String(32), default="RESOLVED", nullable=False)  # RESOLVED | NEEDS_REVIEW | OUT_OF_UNIVERSE
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    raw_category: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_url: Mapped[str] = mapped_column(String(512), nullable=False)
    attachment_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    attachment_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    raw_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    concise_excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    language: Mapped[str] = mapped_column(String(16), default="en", nullable=False)
    # Distinct source timestamps (Section 3.2 — NEVER collapsed!)
    event_occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    issuer_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exchange_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exchange_broadcast_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    license_display_allowed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    extraction_status: Mapped[str] = mapped_column(String(32), default="PARSED", nullable=False)  # PARSED | QUARANTINED | EXTRACTION_FAILED | NEEDS_REVIEW
    dedupe_cluster_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    source_metadata_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


class ResearchEventCluster(Base):
    __tablename__ = "research_event_clusters"
    __table_args__ = (
        Index("ix_res_evt_sec_pub", "security_id", "published_at"),
        Index("ix_res_evt_fingerprint", "security_id", "dedupe_fingerprint"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    dedupe_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_category: Mapped[str | None] = mapped_column(String(128), nullable=True)
    headline: Mapped[str] = mapped_column(String(512), nullable=False)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    materiality: Mapped[str] = mapped_column(String(16), nullable=False)
    impact_horizon: Mapped[str] = mapped_column(String(24), nullable=False)
    event_status: Mapped[str] = mapped_column(String(24), nullable=False)
    procedural_status: Mapped[str] = mapped_column(String(32), default="NOT_APPLICABLE", nullable=False)
    source_tier: Mapped[str] = mapped_column(String(8), nullable=False)
    corroborated_by_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    novelty: Mapped[str] = mapped_column(String(16), default="NEW", nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.8, nullable=False)
    confidence_band: Mapped[str] = mapped_column(String(16), default="HIGH", nullable=False)
    review_status: Mapped[str] = mapped_column(String(24), default="AUTO_STRUCTURED", nullable=False)
    risk_severity: Mapped[str] = mapped_column(String(16), default="NONE", nullable=False)
    normalized_facts_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    price_reaction_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    ai_metadata_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    revision_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    taxonomy_version: Mapped[str] = mapped_column(String(32), default="1.0.0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class ResearchEventEvidence(Base):
    __tablename__ = "research_event_evidence"
    __table_args__ = (Index("ix_res_evid_event", "event_id"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    event_id: Mapped[str] = mapped_column(String(64), ForeignKey("research_event_clusters.id", ondelete="CASCADE"), nullable=False)
    source_item_id: Mapped[str] = mapped_column(String(64), ForeignKey("research_source_items.id", ondelete="CASCADE"), nullable=False)
    source_tier: Mapped[str] = mapped_column(String(8), nullable=False)
    source_url: Mapped[str] = mapped_column(String(512), nullable=False)
    document_pointer: Mapped[str] = mapped_column(String(200), default="body:p1", nullable=False)
    evidence_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    verification_status: Mapped[str] = mapped_column(String(32), default="VERIFIED", nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ResearchEventRevision(Base):
    __tablename__ = "research_event_revisions"
    __table_args__ = (Index("ix_res_rev_event", "event_id", "revision_number"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    event_id: Mapped[str] = mapped_column(String(64), ForeignKey("research_event_clusters.id", ondelete="CASCADE"), nullable=False)
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    prior_status: Mapped[str] = mapped_column(String(32), nullable=False)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    changed_fields_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(String(128), default="SYSTEM", nullable=False)
    source_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# =============================================================================
# 3. Corporate Calendar & Event Clearance (Section 13.3)
# =============================================================================


class ResearchCorporateCalendar(Base):
    __tablename__ = "research_corporate_calendar"
    __table_args__ = (
        Index("ix_res_cal_sec_date", "security_id", "scheduled_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    event_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("research_event_clusters.id"), nullable=True)
    source_code: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    purpose: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    scheduled_date: Mapped[date] = mapped_column(Date, nullable=False)
    scheduled_time_ist: Mapped[str | None] = mapped_column(String(16), nullable=True)  # e.g. "16:30" (after close!)
    effective_exposed_session: Mapped[date] = mapped_column(Date, nullable=False)
    precision: Mapped[str] = mapped_column(String(24), default="DATE_ONLY", nullable=False)  # EXACT_TIME | DATE_ONLY | TENTATIVE
    calendar_status: Mapped[str] = mapped_column(String(24), default="SCHEDULED", nullable=False)  # SCHEDULED | REVISED | SUPERSEDED | CANCELLED
    superseded_by_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ResearchEventClearance(Base):
    __tablename__ = "research_event_clearance"
    __table_args__ = (
        Index("ix_res_clr_sec_sess", "security_id", "session_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    research_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("research_runs.id", ondelete="CASCADE"), nullable=False)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    holding_window_start: Mapped[date] = mapped_column(Date, nullable=False)
    holding_window_end: Mapped[date] = mapped_column(Date, nullable=False)
    calendar_coverage_status: Mapped[str] = mapped_column(String(32), nullable=False)
    clearance_state: Mapped[str] = mapped_column(String(40), nullable=False)
    results_blackout_triggered: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    risk_severity: Mapped[str] = mapped_column(String(16), default="NONE", nullable=False)
    reason_codes_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    upcoming_events_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    policy_version: Mapped[str] = mapped_column(String(32), default="4.0.0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# =============================================================================
# 4. F&O Positioning, Option Chain, Participant Context & MWPL Ban (13.4)
# =============================================================================


class ResearchFnoContractObservation(Base):
    __tablename__ = "research_fno_contract_observations"
    __table_args__ = (
        UniqueConstraint("security_id", "session_date", "expiry_date", "contract_type", name="uq_res_fno_obs"),
        Index("ix_res_fno_sec_sess", "security_id", "session_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    contract_id: Mapped[str] = mapped_column(String(128), nullable=False)
    contract_type: Mapped[str] = mapped_column(String(24), default="FUTSTK", nullable=False)
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False)
    expiry_tier: Mapped[str] = mapped_column(String(16), default="NEAR_MONTH", nullable=False)
    days_to_expiry: Mapped[int] = mapped_column(Integer, nullable=False)
    lot_size: Mapped[int] = mapped_column(Integer, nullable=False)
    lot_size_version: Mapped[str] = mapped_column(String(64), default="effective_dated", nullable=False)
    spot_close: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    futures_open: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    futures_high: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    futures_low: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    futures_close: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    prev_futures_close: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    price_change_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    open_interest_units: Mapped[int] = mapped_column(BigInteger, nullable=False)
    open_interest_contracts: Mapped[int] = mapped_column(BigInteger, nullable=False)
    prev_same_contract_oi_units: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    oi_change_units: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    oi_change_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    futures_volume: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    basis_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    annualized_basis_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    quadrant: Mapped[str] = mapped_column(String(32), nullable=False)
    roll_status: Mapped[str] = mapped_column(String(40), default="SAME_CONTRACT_COMPARABLE", nullable=False)
    source_code: Mapped[str] = mapped_column(String(64), default="NSE_FO_UDIFF_BHAVCOPY", nullable=False)
    source_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    quality_status: Mapped[str] = mapped_column(String(24), default="VALID", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ResearchOptionChainSnapshot(Base):
    __tablename__ = "research_option_chain_snapshots"
    __table_args__ = (
        Index("ix_res_oc_sec_sess", "security_id", "session_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False)
    snapshot_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    spot_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    atm_strike: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    strike_window_each_side: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    pcr_window_oi: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    max_call_oi_strike: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    max_put_oi_strike: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    valid_strike_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    quality_status: Mapped[str] = mapped_column(String(24), default="VALID", nullable=False)
    source_code: Mapped[str] = mapped_column(String(64), default="NSE_OPTION_CHAIN", nullable=False)
    summary_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


class ResearchOptionChainStrike(Base):
    __tablename__ = "research_option_chain_strikes"
    __table_args__ = (Index("ix_res_oc_strike_snap", "snapshot_id", "strike_price"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    snapshot_id: Mapped[str] = mapped_column(String(64), ForeignKey("research_option_chain_snapshots.id", ondelete="CASCADE"), nullable=False)
    strike_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    option_type: Mapped[str] = mapped_column(String(4), nullable=False)  # CE | PE
    ltp: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    open_interest: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    oi_change: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    volume: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    quality_status: Mapped[str] = mapped_column(String(24), default="VALID", nullable=False)


class ResearchParticipantDerivativesContext(Base):
    __tablename__ = "research_participant_derivatives_context"
    __table_args__ = (
        UniqueConstraint("session_date", "participant_category", "product_family", name="uq_res_part_oi"),
        Index("ix_res_part_sess", "session_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    participant_category: Mapped[str] = mapped_column(String(32), nullable=False)  # FII | DII | PRO | CLIENT
    product_family: Mapped[str] = mapped_column(String(32), nullable=False)  # INDEX_FUTURES | STOCK_FUTURES | INDEX_OPTIONS | STOCK_OPTIONS
    long_contracts: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    short_contracts: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    net_contracts: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    net_change_dod: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    scope: Mapped[str] = mapped_column(String(32), default="MARKET_WIDE_ONLY", nullable=False)
    disclaimer: Mapped[str] = mapped_column(
        Text,
        default="Market-wide participant derivatives statistics ONLY. Never attributed to any individual stock.",
        nullable=False,
    )
    source_code: Mapped[str] = mapped_column(String(64), default="NSE_FO_PARTICIPANT_OI", nullable=False)
    source_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ResearchMwplBanSnapshot(Base):
    __tablename__ = "research_mwpl_ban_snapshots"
    __table_args__ = (
        UniqueConstraint("security_id", "effective_session", name="uq_res_mwpl_ban"),
        Index("ix_res_mwpl_sess", "effective_session"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    effective_session: Mapped[date] = mapped_column(Date, nullable=False)
    mwpl_limit: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    combined_oi: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    mwpl_utilization_pct: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), nullable=True)
    in_fno_ban: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    segment_scope: Mapped[str] = mapped_column(String(32), default="DERIVATIVES_ONLY", nullable=False)
    cash_equity_blocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # Always False for F&O ban!
    source_code: Mapped[str] = mapped_column(String(64), default="NSE_MWPL_BAN_LIST", nullable=False)
    source_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    parser_version: Mapped[str] = mapped_column(String(32), default="mwpl-v1", nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# =============================================================================
# 5. Bulk/Block Deals, Restrictions, Chart Insights & Research Reports (13.5)
# =============================================================================


class ResearchBulkBlockDeal(Base):
    __tablename__ = "research_bulk_block_deals"
    __table_args__ = (
        UniqueConstraint("source_code", "deal_external_id", "revision_number", name="uq_res_deal_rev"),
        Index("ix_res_deal_sec_date", "security_id", "trade_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    source_code: Mapped[str] = mapped_column(String(64), default="NSE_BULK_BLOCK_DEALS", nullable=False)
    deal_external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    revision_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    deal_type: Mapped[str] = mapped_column(String(24), nullable=False)  # BULK | BLOCK | DERIVED_BULK
    client_name_exact: Mapped[str] = mapped_column(String(256), nullable=False)  # Exactly as published; NEVER inferred!
    side: Mapped[str] = mapped_column(String(16), nullable=False)  # BUY | SELL | UNKNOWN
    quantity: Mapped[int] = mapped_column(BigInteger, nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    turnover_inr: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False)
    remarks: Mapped[str | None] = mapped_column(String(256), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ResearchRestrictionSnapshot(Base):
    __tablename__ = "research_restriction_snapshots"
    __table_args__ = (Index("ix_res_restr_sec_sess", "security_id", "effective_session"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    effective_session: Mapped[date] = mapped_column(Date, nullable=False)
    restriction_type: Mapped[str] = mapped_column(String(48), nullable=False)  # ASM | GSM | ESM | T2T | PCA | SUSPENSION | FNO_BAN | GOVERNANCE
    stage_or_category: Mapped[str] = mapped_column(String(64), nullable=False)
    segment_scope: Mapped[str] = mapped_column(String(32), default="CASH_EQUITY", nullable=False)
    governance_level: Mapped[str] = mapped_column(String(24), nullable=False)  # INFO | REVIEW_REQUIRED | BLOCK_NEW_LONG
    procedural_status: Mapped[str] = mapped_column(String(32), default="NOT_APPLICABLE", nullable=False)
    source_code: Mapped[str] = mapped_column(String(64), nullable=False)
    evidence_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    config_version: Mapped[str] = mapped_column(String(32), default="4.0.0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ResearchChartInsight(Base):
    __tablename__ = "research_chart_insights"
    __table_args__ = (Index("ix_res_ci_sec_sess", "security_id", "session_date", "insight_type"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    research_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("research_runs.id", ondelete="CASCADE"), nullable=False)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    insight_type: Mapped[str] = mapped_column(String(40), nullable=False)  # AVWAP | VOLUME_PROFILE | FIBONACCI | OBV_DIVERGENCE | RSI_DIVERGENCE | SR_CONTEXT
    status: Mapped[str] = mapped_column(String(32), nullable=False)  # AVAILABLE | NOT_AVAILABLE | INSUFFICIENT_DATA | LOW_CONFIDENCE
    approximation_label: Mapped[str | None] = mapped_column(String(64), nullable=True)  # e.g. ESTIMATED_BAR_VOLUME_PROFILE | BAR_APPROXIMATION_15M
    calculation_method: Mapped[str] = mapped_column(String(64), nullable=False)
    formula_version: Mapped[str] = mapped_column(String(32), default="ci-v4.0.0", nullable=False)
    score_contribution: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("0"), nullable=False)  # Always 0!
    payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ResearchRun(Base):
    __tablename__ = "research_runs"
    __table_args__ = (Index("ix_res_runs_sess", "session_date", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="RUNNING", nullable=False)
    is_latest_for_session: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    phase2_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phase3_provisional_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phase3_final_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_watermark_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    model_version: Mapped[str] = mapped_column(String(32), default="4.0.0", nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    data_mode: Mapped[str] = mapped_column(String(32), default="LIVE_OFFICIAL", nullable=False)
    expected_securities: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    processed_securities: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cleared_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    blocked_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    review_required_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    data_incomplete_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    fno_eligible_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    fno_na_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source_coverage_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    metrics_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    alerts_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    supersedes_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ResearchRunCheckpoint(Base):
    __tablename__ = "research_run_checkpoints"
    __table_args__ = (UniqueConstraint("research_run_id", "partition_key", name="uq_res_run_ckpt"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    research_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("research_runs.id", ondelete="CASCADE"), nullable=False)
    partition_key: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="COMPLETED", nullable=False)
    processed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class ResearchReportSnapshot(Base):
    __tablename__ = "research_report_snapshots"
    __table_args__ = (
        UniqueConstraint("research_run_id", "security_id", name="uq_res_report_run_sec"),
        Index("ix_res_report_sec_sess", "security_id", "session_date"),
        Index("ix_res_report_run_clr", "research_run_id", "clearance_state"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    research_run_id: Mapped[str] = mapped_column(String(64), ForeignKey("research_runs.id", ondelete="CASCADE"), nullable=False)
    security_id: Mapped[str] = mapped_column(String(64), ForeignKey("nse_swing_instruments.id"), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    company_name: Mapped[str] = mapped_column(String(256), nullable=False)
    index_memberships_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    phase3_screening_result_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    phase3_technical_state: Mapped[str] = mapped_column(String(40), nullable=False)
    provisional_score_90: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    catalyst_points_earned: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    catalyst_points_available: Mapped[Decimal] = mapped_column(Numeric(8, 4), default=Decimal("0"), nullable=False)
    final_score_100: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    final_score_band: Mapped[str | None] = mapped_column(String(32), nullable=True)
    final_outcome_status: Mapped[str] = mapped_column(String(40), nullable=False)
    weight_profile_id: Mapped[str] = mapped_column(String(48), default="STANDARD_10_PT_V1", nullable=False)
    clearance_state: Mapped[str] = mapped_column(String(40), nullable=False)
    phase5_handoff_action: Mapped[str] = mapped_column(String(32), nullable=False)
    fno_applicability: Mapped[str] = mapped_column(String(32), nullable=False)  # APPLICABLE | NOT_APPLICABLE
    fno_quadrant: Mapped[str] = mapped_column(String(32), default="NOT_APPLICABLE", nullable=False)
    in_fno_ban: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    next_event_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    next_event_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_coverage_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    primary_reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_superseded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    report_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    phase5_payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    source_watermark_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    model_version: Mapped[str] = mapped_column(String(32), default="4.0.0", nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class ScreeningCatalystPositioningComponent(Base):
    __tablename__ = "screening_catalyst_positioning_components"
    __table_args__ = (Index("ix_res_cat_comp_report", "research_report_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    research_report_id: Mapped[str] = mapped_column(String(64), ForeignKey("research_report_snapshots.id", ondelete="CASCADE"), nullable=False)
    screening_result_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    component_code: Mapped[str] = mapped_column(String(64), nullable=False)  # verified_catalyst | event_calendar | fno_positioning | bulk_block_deals
    points_earned: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    raw_max_points: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    effective_max_points: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)  # AVAILABLE | AVAILABLE_NEUTRAL | NOT_APPLICABLE | UNKNOWN | BLOCKED | REVIEW_REQUIRED
    weight_profile_id: Mapped[str] = mapped_column(String(48), nullable=False)
    subcomponents_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    evidence_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    reason_codes_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    calculation_version: Mapped[str] = mapped_column(String(32), default="4.0.0", nullable=False)
