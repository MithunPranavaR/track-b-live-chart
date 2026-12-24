"""Isolated PostgreSQL ORM Models for Multibagger Lab (`mb_*`, Migrations v26–v28).

STRICT INVARIANTS:
- Isolated from all `nse_swing_*` and `rf_*` tables.
- Canonical company identity is keyed by stable `company_id` / ISIN (never raw ticker symbol alone).
- Every historical filing & corporate event stores `broadcast_date` / `broadcast_timestamp_utc` so
  downstream point-in-time queries ALWAYS filter by public availability, never by `event_date`.
- All research runs, dossiers, DNA runs, models, and candidate snapshots are append-only & versioned.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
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


class MbCompanyMaster(Base):
    """Canonical NSE company identity master (Mainboard, SME, Delisted, Suspended, Merged)."""

    __tablename__ = "mb_company_master"
    __table_args__ = (
        UniqueConstraint("isin", name="uq_mb_company_isin"),
        Index("ix_mb_company_symbol", "current_symbol"),
        Index("ix_mb_company_segment_status", "listing_segment", "status"),
    )

    company_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    isin: Mapped[str | None] = mapped_column(String(20), nullable=True)
    current_symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    legal_name: Mapped[str] = mapped_column(String(220), nullable=False)
    historical_symbols_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    historical_names_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    listing_segment: Mapped[str] = mapped_column(String(24), nullable=False, default="MAINBOARD")  # MAINBOARD | SME | INDEX
    series: Mapped[str] = mapped_column(String(16), nullable=False, default="EQ")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ACTIVE")  # ACTIVE | DELISTED | SUSPENDED | MERGED
    is_sme: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_illiquid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_benchmark_seed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    listing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    delisting_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    delisting_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    suspension_dates_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    face_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    paid_up_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    provider_instrument_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sector: Mapped[str | None] = mapped_column(String(120), nullable=True)
    industry: Mapped[str | None] = mapped_column(String(160), nullable=True)
    source_provenance: Mapped[str] = mapped_column(String(120), nullable=False, default="NSE_OFFICIAL_AND_UPSTOX")
    pit_qualification: Mapped[str] = mapped_column(String(48), nullable=False, default="BENCHMARK_VERIFIED")
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class MbSymbolHistory(Base):
    """Effective-dated rename, symbol-change, merger, demerger, suspension & delisting lineage."""

    __tablename__ = "mb_symbol_history"
    __table_args__ = (
        UniqueConstraint(
            "company_id", "event_type", "old_symbol", "new_symbol", "effective_date",
            name="uq_mb_sym_hist_key",
        ),
        Index("ix_mb_sym_hist_company", "company_id", "effective_date"),
        Index("ix_mb_sym_hist_old_sym", "old_symbol"),
    )

    history_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    company_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("mb_company_master.company_id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    old_symbol: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    new_symbol: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    old_name: Mapped[str | None] = mapped_column(String(220), nullable=True)
    new_name: Mapped[str | None] = mapped_column(String(220), nullable=True)
    related_company_id: Mapped[str | None] = mapped_column(String(48), nullable=True)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    broadcast_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    ratio_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    source_ref: Mapped[str] = mapped_column(String(160), nullable=False, default="NSE_SYMBOLCHANGE_CSV")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbDailyPrice(Base):
    """Isolated Multibagger daily OHLCV history (2011..present) with explicit price-basis tracking."""

    __tablename__ = "mb_daily_prices"
    __table_args__ = (
        UniqueConstraint("company_id", "trade_date", "price_basis", name="uq_mb_daily_price_key"),
        Index("ix_mb_daily_price_lookup", "company_id", "price_basis", "trade_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("mb_company_master.company_id", ondelete="CASCADE"), nullable=False
    )
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    price_basis: Mapped[str] = mapped_column(String(32), nullable=False, default="UPSTOX_SPLIT_BONUS_ADJUSTED")
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    source_id: Mapped[str] = mapped_column(String(48), nullable=False, default="upstox_v3_daily")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbCorporateAction(Base):
    """Official NSE corporate actions with proven Upstox-vs-BhavCopy incremental adjustment factors."""

    __tablename__ = "mb_corporate_actions"
    __table_args__ = (
        UniqueConstraint("company_id", "ex_date", "action_type", "subject_hash", name="uq_mb_ca_key"),
        Index("ix_mb_ca_company_ex", "company_id", "ex_date"),
    )

    action_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    company_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("mb_company_master.company_id", ondelete="CASCADE"), nullable=False
    )
    ex_date: Mapped[date] = mapped_column(Date, nullable=False)
    record_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    broadcast_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    action_type: Mapped[str] = mapped_column(String(32), nullable=False)
    subject_raw: Mapped[str] = mapped_column(Text, nullable=False)
    subject_hash: Mapped[str] = mapped_column(String(32), nullable=False)
    ratio_numerator: Mapped[float | None] = mapped_column(Float, nullable=True)
    ratio_denominator: Mapped[float | None] = mapped_column(Float, nullable=True)
    cash_amount_per_share: Mapped[float | None] = mapped_column(Float, nullable=True)
    rights_offer_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    face_value_after: Mapped[float | None] = mapped_column(Float, nullable=True)
    included_in_upstox_price: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    upstox_adj_factor: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    verified_against_bhavcopy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    bhavcopy_vs_upstox_proof_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    successor_company_id: Mapped[str | None] = mapped_column(String(48), nullable=True)
    successor_symbol: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source_ref: Mapped[str] = mapped_column(String(120), nullable=False, default="NSE_CORPORATE_ACTIONS_API")
    raw_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbFilingInventory(Base):
    """Point-in-time inventory of official NSE financial & shareholding filings (strictly keyed by broadcast_date)."""

    __tablename__ = "mb_filing_inventory"
    __table_args__ = (
        UniqueConstraint("company_id", "filing_type", "period_end_date", "consolidated", "source_endpoint", name="uq_mb_filing_key"),
        Index("ix_mb_filing_company_bcast", "company_id", "broadcast_date"),
    )

    filing_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    company_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("mb_company_master.company_id", ondelete="CASCADE"), nullable=False
    )
    filing_type: Mapped[str] = mapped_column(String(40), nullable=False)
    period_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    broadcast_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    broadcast_timestamp_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consolidated: Mapped[str] = mapped_column(String(24), nullable=False, default="Consolidated")
    audited: Mapped[str | None] = mapped_column(String(24), nullable=True)
    xbrl_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_endpoint: Mapped[str] = mapped_column(String(80), nullable=False)
    raw_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbAuditRun(Base):
    """Append-only Multibagger Lab step audit runs."""

    __tablename__ = "mb_audit_runs"
    __table_args__ = (Index("ix_mb_audit_step_created", "step_code", "created_at"),)

    run_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    step_code: Mapped[str] = mapped_column(String(32), nullable=False)
    profile_code: Mapped[str] = mapped_column(String(48), nullable=False, default="NSE_MULTIBAGGER_5Y_RESEARCH")
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    companies_audited: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbWealthCohort(Base):
    """Append-only exact whole-share ₹1,00,000 wealth calculations across 5Y cohorts & informational windows."""

    __tablename__ = "mb_wealth_cohorts"
    __table_args__ = (
        UniqueConstraint("run_id", "company_id", "cohort_type", "entry_date", name="uq_mb_wealth_cohort_key"),
        Index("ix_mb_wealth_company_type", "company_id", "cohort_type"),
        Index("ix_mb_wealth_run", "run_id"),
    )

    cohort_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("mb_audit_runs.run_id", ondelete="CASCADE"), nullable=False
    )
    company_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("mb_company_master.company_id", ondelete="CASCADE"), nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    cohort_type: Mapped[str] = mapped_column(String(40), nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    exit_date: Mapped[date] = mapped_column(Date, nullable=False)
    holding_years: Mapped[float] = mapped_column(Float, nullable=False)
    initial_investment_inr: Mapped[float] = mapped_column(Float, nullable=False, default=100_000.0)
    entry_price_actual: Mapped[float] = mapped_column(Float, nullable=False)
    exit_price_actual: Mapped[float] = mapped_column(Float, nullable=False)
    initial_whole_shares: Mapped[int] = mapped_column(Integer, nullable=False)
    unused_cash_inr: Mapped[float] = mapped_column(Float, nullable=False)
    final_shares_after_ca: Mapped[float] = mapped_column(Float, nullable=False)
    rights_additional_capital_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    demerger_successor_value_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cash_dividends_total_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    entry_exit_costs_zerodha_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    entry_exit_costs_upstox_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    price_only_ending_value_inr: Mapped[float] = mapped_column(Float, nullable=False)
    cash_div_ending_value_inr: Mapped[float] = mapped_column(Float, nullable=False)
    reinvested_tsr_ending_value_inr: Mapped[float] = mapped_column(Float, nullable=False)
    net_post_cost_zerodha_ending_inr: Mapped[float] = mapped_column(Float, nullable=False)
    net_post_cost_upstox_ending_inr: Mapped[float] = mapped_column(Float, nullable=False)
    terminal_wealth_multiple: Mapped[float] = mapped_column(Float, nullable=False)
    price_only_multiple: Mapped[float] = mapped_column(Float, nullable=False)
    reinvested_tsr_multiple: Mapped[float] = mapped_column(Float, nullable=False)
    cagr_pct: Mapped[float] = mapped_column(Float, nullable=False)
    absolute_return_pct: Mapped[float] = mapped_column(Float, nullable=False)
    max_interim_drawdown_pct: Mapped[float] = mapped_column(Float, nullable=False)
    worst_interim_loss_from_entry_pct: Mapped[float] = mapped_column(Float, nullable=False)
    peak_wealth_multiple: Mapped[float] = mapped_column(Float, nullable=False)
    peak_wealth_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    time_to_2x_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    time_to_5x_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    qualifies_terminal_5x: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    path_5x_classification: Mapped[str] = mapped_column(String(32), nullable=False, default="NONE")
    terminal_tier: Mapped[str] = mapped_column(String(32), nullable=False)
    tax_basis_label: Mapped[str] = mapped_column(String(48), nullable=False, default="PRE_TAX_NET_OF_CHARGES")
    status_code: Mapped[str] = mapped_column(String(32), nullable=False, default="COMPLETE")
    audit_detail_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbDemergerLink(Base):
    """Explicit parent -> successor share entitlement links for NSE demergers (prevents false crashes)."""

    __tablename__ = "mb_demerger_links"
    __table_args__ = (
        UniqueConstraint("parent_company_id", "successor_symbol", "ex_date", name="uq_mb_demerger_key"),
    )

    link_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    parent_company_id: Mapped[str] = mapped_column(String(48), nullable=False)
    parent_symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    successor_company_id: Mapped[str | None] = mapped_column(String(48), nullable=True)
    successor_symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    successor_isin: Mapped[str | None] = mapped_column(String(20), nullable=True)
    ex_date: Mapped[date] = mapped_column(Date, nullable=False)
    ratio_numerator: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    ratio_denominator: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    upstox_parent_adjusted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    upstox_parent_adj_factor: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    valuation_status: Mapped[str] = mapped_column(String(40), nullable=False, default="LINKED_SUCCESSOR_SERIES")
    source_ref: Mapped[str] = mapped_column(String(160), nullable=False, default="NSE_OFFICIAL_DEMERGER_CIRCULAR_VERIFIED")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbDataQualityFlag(Base):
    """Universe-wide Multibagger data-quality audit flags (stored separately; never fabricated)."""

    __tablename__ = "mb_data_quality_flags"
    __table_args__ = (
        UniqueConstraint("company_id", "trade_date", "flag_type", name="uq_mb_dq_flag_key"),
    )

    flag_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    company_id: Mapped[str] = mapped_column(String(48), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    flag_type: Mapped[str] = mapped_column(String(48), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="WARNING")
    resolved_action: Mapped[str] = mapped_column(String(64), nullable=False, default="LOGGED_ONLY")
    detail_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbIngestionJob(Base):
    """Resumable job checkpoint tracking across all long-running Multibagger Lab stages."""

    __tablename__ = "mb_ingestion_jobs"

    job_name: Mapped[str] = mapped_column(String(80), primary_key=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")
    cursor_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    total_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    meta_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class MbUniverseSnapshot(Base):
    """Point-in-time NSE BhavCopy universe membership snapshots (2016..2026 incl. delisted stocks)."""

    __tablename__ = "mb_universe_snapshots"
    __table_args__ = (
        UniqueConstraint("snapshot_date", "symbol", "series", name="uq_mb_univ_snap_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    company_id: Mapped[str | None] = mapped_column(String(48), nullable=True)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    isin: Mapped[str | None] = mapped_column(String(20), nullable=True)
    series: Mapped[str] = mapped_column(String(16), nullable=False, default="EQ")
    close_raw: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    listing_segment: Mapped[str] = mapped_column(String(24), nullable=False, default="MAINBOARD")
    pit_confidence: Mapped[str] = mapped_column(String(40), nullable=False, default="BHAVCOPY_OFFICIAL_PIT")
    source_ref: Mapped[str] = mapped_column(String(120), nullable=False, default="NSE_BHAVCOPY_OFFICIAL")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbPitFinancial(Base):
    """Point-in-time normalized NSE XBRL financial statement rows (strictly keyed by broadcast_date)."""

    __tablename__ = "mb_pit_financials"
    __table_args__ = (
        UniqueConstraint(
            "company_id", "period_end_date", "statement_type", "frequency", "broadcast_date",
            name="uq_mb_pit_fin_key",
        ),
    )

    fin_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    company_id: Mapped[str] = mapped_column(String(48), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    period_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    broadcast_date: Mapped[date] = mapped_column(Date, nullable=False)
    broadcast_timestamp_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    statement_type: Mapped[str] = mapped_column(String(24), nullable=False, default="CONSOLIDATED")  # CONSOLIDATED | STANDALONE
    frequency: Mapped[str] = mapped_column(String(24), nullable=False, default="QUARTERLY")  # QUARTERLY | ANNUAL
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    units_original: Mapped[str] = mapped_column(String(32), nullable=False, default="INR_CR")
    revenue_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    other_income_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_expenses_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    gross_profit_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    ebitda_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    operating_profit_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    depreciation_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    interest_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    pbt_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    tax_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    pat_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    eps_basic: Mapped[float | None] = mapped_column(Float, nullable=True)
    eps_diluted: Mapped[float | None] = mapped_column(Float, nullable=True)
    equity_share_capital_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_worth_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_debt_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    cash_and_equiv_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_assets_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    current_assets_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    current_liabilities_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    cfo_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    capex_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    fcf_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_endpoint: Mapped[str] = mapped_column(String(80), nullable=False, default="NSE_XBRL")
    validation_status: Mapped[str] = mapped_column(String(32), nullable=False, default="PARSED_VERIFIED")
    xbrl_tags_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbPitShareholding(Base):
    """Point-in-time normalized NSE Shareholding Pattern XBRL rows (strictly keyed by broadcast_date)."""

    __tablename__ = "mb_pit_shareholding"
    __table_args__ = (
        UniqueConstraint("company_id", "period_end_date", "broadcast_date", name="uq_mb_pit_shp_key"),
    )

    shp_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    company_id: Mapped[str] = mapped_column(String(48), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    period_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    broadcast_date: Mapped[date] = mapped_column(Date, nullable=False)
    promoter_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    promoter_group_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    pledged_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    public_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    fii_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    dii_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mf_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    insurance_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    govt_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_shares: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    validation_status: Mapped[str] = mapped_column(String(32), nullable=False, default="PARSED_VERIFIED")
    raw_meta_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbPitAnnouncement(Base):
    """Point-in-time official NSE corporate announcements with 1/5/20/60/120D price & RVol reactions."""

    __tablename__ = "mb_pit_announcements"
    __table_args__ = (
        UniqueConstraint("company_id", "broadcast_date", "headline_hash", name="uq_mb_pit_ann_key"),
    )

    ann_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    company_id: Mapped[str] = mapped_column(String(48), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    broadcast_date: Mapped[date] = mapped_column(Date, nullable=False)
    broadcast_timestamp_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    event_category: Mapped[str] = mapped_column(String(48), nullable=False, default="GENERAL")
    headline: Mapped[str] = mapped_column(Text, nullable=False)
    headline_hash: Mapped[str] = mapped_column(String(32), nullable=False)
    summary_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    attachment_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_material: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ret_1d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_5d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_20d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_60d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_120d_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    rvol_1d: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_ref: Mapped[str] = mapped_column(String(80), nullable=False, default="NSE_CORPORATE_ANNOUNCEMENTS")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbCompanyDossier(Base):
    """Append-only forensic historical winner & current candidate research dossiers + Independent Skeptic verdicts."""

    __tablename__ = "mb_company_dossiers"

    dossier_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    company_id: Mapped[str] = mapped_column(String(48), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    dossier_type: Mapped[str] = mapped_column(String(64), nullable=False, default="HISTORICAL_WINNER")
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    skeptic_verdict: Mapped[str] = mapped_column(String(64), nullable=False, default="PENDING")
    confidence_label: Mapped[str] = mapped_column(String(64), nullable=False, default="VERIFIED_PRIMARY_SOURCE")
    full_dossier_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbMatchedControl(Base):
    """Entry-date matched non-winner controls (flat, 2x-3x, failed rallies, capital destruction, delisted)."""

    __tablename__ = "mb_matched_controls"

    pair_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    winner_company_id: Mapped[str] = mapped_column(String(48), nullable=False)
    winner_symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    control_company_id: Mapped[str] = mapped_column(String(48), nullable=False)
    control_symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    winner_5y_multiple: Mapped[float] = mapped_column(Float, nullable=False)
    control_5y_multiple: Mapped[float] = mapped_column(Float, nullable=False)
    control_outcome_label: Mapped[str] = mapped_column(String(64), nullable=False)
    match_quality: Mapped[str] = mapped_column(String(80), nullable=False, default="SECTOR_AND_PRICE_MATCHED")
    match_criteria_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbCommonDnaRun(Base):
    """Append-only Common-DNA lift tables & empirical archetype discovery runs."""

    __tablename__ = "mb_common_dna_runs"

    dna_run_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    universe_scope: Mapped[str] = mapped_column(String(96), nullable=False, default="NSE_MAINBOARD_FULL")
    survivorship_flag: Mapped[str] = mapped_column(String(96), nullable=False, default="SURVIVORSHIP_ADJUSTED_BHAVCOPY_PIT")
    winners_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    controls_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    feature_lift_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    archetypes_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    summary_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbScreenerModel(Base):
    """Append-only Per-Winner Individual Screeners (Step 5A), Common Screener & Chronological ML Models (Step 5)."""

    __tablename__ = "mb_screener_models"

    model_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    model_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    # INDIVIDUAL_WINNER_SCREENER | COMMON_RULE_SCREENER | ML_LOGISTIC | ML_RF | ML_GBDT
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False, default="v1.0")
    source_company_id: Mapped[str | None] = mapped_column(String(48), nullable=True)
    source_symbol: Mapped[str | None] = mapped_column(String(40), nullable=True)
    validation_status: Mapped[str] = mapped_column(String(80), nullable=False, default="EXPERIMENTAL_RESEARCH_RANKING")
    survivorship_flag: Mapped[str] = mapped_column(String(96), nullable=False, default="SURVIVORSHIP_ADJUSTED_BHAVCOPY_PIT")
    rules_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    backtest_metrics_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbCandidateSnapshot(Base):
    """Append-only current NSE Multibagger candidate scoring snapshots (`MULTIBAGGER_RESEARCH_SCORE_V1`)."""

    __tablename__ = "mb_candidate_snapshots"
    __table_args__ = (
        UniqueConstraint("run_id", "company_id", name="uq_mb_cand_run_co"),
    )

    snapshot_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    company_id: Mapped[str] = mapped_column(String(48), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    legal_name: Mapped[str] = mapped_column(String(220), nullable=False)
    listing_segment: Mapped[str] = mapped_column(String(24), nullable=False, default="MAINBOARD")
    sector: Mapped[str | None] = mapped_column(String(120), nullable=True)
    industry: Mapped[str | None] = mapped_column(String(160), nullable=True)
    market_cap_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    market_cap_band: Mapped[str | None] = mapped_column(String(32), nullable=True)
    score_version: Mapped[str] = mapped_column(String(64), nullable=False, default="MULTIBAGGER_RESEARCH_SCORE_V1")
    ranking_label: Mapped[str] = mapped_column(String(64), nullable=False, default="EXPERIMENTAL_RESEARCH_RANKING")
    overall_rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sector_rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    composite_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    data_completeness_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    skeptic_verdict: Mapped[str] = mapped_column(String(64), nullable=False, default="WATCHLIST")
    detail_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbProspectiveLedger(Base):
    """Immutable append-only prospective candidate ledger (Workstream 6 — NEVER overwrites past scores!)."""

    __tablename__ = "mb_prospective_ledger"
    __table_args__ = (
        UniqueConstraint("selection_date", "company_id", "model_version", name="uq_mb_prosp_date_co_ver"),
        Index("ix_mb_prosp_date_rank", "selection_date", "overall_rank"),
    )

    entry_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    selection_date: Mapped[date] = mapped_column(Date, nullable=False)
    run_id: Mapped[str] = mapped_column(String(36), nullable=False)
    company_id: Mapped[str] = mapped_column(String(48), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    legal_name: Mapped[str] = mapped_column(String(220), nullable=False)
    listing_segment: Mapped[str] = mapped_column(String(24), nullable=False, default="MAINBOARD")
    sector: Mapped[str | None] = mapped_column(String(120), nullable=True)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False, default="MULTIBAGGER_RESEARCH_SCORE_V1")
    ranking_label: Mapped[str] = mapped_column(String(64), nullable=False, default="EXPERIMENTAL_RESEARCH_RANKING")
    overall_rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sector_rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    composite_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    data_completeness_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    skeptic_verdict: Mapped[str] = mapped_column(String(64), nullable=False, default="WATCHLIST")
    entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    market_cap_cr: Mapped[float | None] = mapped_column(Float, nullable=True)
    pe_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    pb_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    roe_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    roce_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    debt_to_equity: Mapped[float | None] = mapped_column(Float, nullable=True)
    top_characteristics_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    analogues_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    financial_snapshot_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbProspectiveEvaluation(Base):
    """Append-only prospective horizon evaluations (1M, 3M, 6M, 12M, 24M, 36M, 60M vs Nifty 500 & Sector)."""

    __tablename__ = "mb_prospective_evaluations"
    __table_args__ = (
        UniqueConstraint("entry_id", "horizon_months", "eval_date", name="uq_mb_prosp_eval_key"),
    )

    eval_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    entry_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("mb_prospective_ledger.entry_id", ondelete="CASCADE"), nullable=False
    )
    selection_date: Mapped[date] = mapped_column(Date, nullable=False)
    eval_date: Mapped[date] = mapped_column(Date, nullable=False)
    horizon_months: Mapped[int] = mapped_column(Integer, nullable=False)  # 1, 3, 6, 12, 24, 36, 60
    is_matured: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    eval_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    stock_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    stock_multiple: Mapped[float | None] = mapped_column(Float, nullable=True)
    nifty500_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    excess_vs_nifty500_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    sector_median_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    excess_vs_sector_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_drawdown_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    reached_2x: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reached_3x: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reached_5x: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    capital_destruction_50pct: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    failed_below_1x: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rank_stability_delta: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbAnnualReportRef(Base):
    """Official NSE Annual Report PDF/ZIP references & extraction status where XBRL lacks BS/CF tags."""

    __tablename__ = "mb_annual_report_refs"
    __table_args__ = (
        UniqueConstraint("company_id", "from_year", "to_year", name="uq_mb_ar_co_fy"),
    )

    ar_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    company_id: Mapped[str] = mapped_column(String(48), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    from_year: Mapped[str] = mapped_column(String(12), nullable=False)
    to_year: Mapped[str] = mapped_column(String(12), nullable=False)
    broadcast_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    file_url: Mapped[str] = mapped_column(Text, nullable=False)
    extraction_status: Mapped[str] = mapped_column(String(48), nullable=False, default="OFFICIAL_NSE_AR_INDEXED")
    extracted_fields_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbV2PaperPortfolio(Base):
    """Isolated Multibagger Lab V2 Paper Portfolio (Zero Live Orders — Research Tracking Only)."""

    __tablename__ = "mb_v2_paper_portfolios"

    portfolio_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), nullable=False, default="MULTIBAGGER_V2_INFLECTION_SHORTLIST_V1")
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    initial_capital_inr: Mapped[float] = mapped_column(Float, nullable=False, default=1_000_000.0)
    cash_inr: Mapped[float] = mapped_column(Float, nullable=False, default=1_000_000.0)
    invested_cost_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    current_market_value_inr: Mapped[float] = mapped_column(Float, nullable=False, default=1_000_000.0)
    total_charges_paid_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    realized_pnl_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    nifty500_start_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE_PAPER")
    meta_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class MbV2PaperPosition(Base):
    """Individual paper holdings & quarterly thesis-broken exit log for Multibagger Lab V2."""

    __tablename__ = "mb_v2_paper_positions"
    __table_args__ = (
        UniqueConstraint("portfolio_id", "company_id", "entry_date", name="uq_mb_v2_pos_key"),
    )

    position_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    portfolio_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("mb_v2_paper_portfolios.portfolio_id", ondelete="CASCADE"), nullable=False
    )
    company_id: Mapped[str] = mapped_column(String(48), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    sector: Mapped[str | None] = mapped_column(String(120), nullable=True)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    shares: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_cost_inr: Mapped[float] = mapped_column(Float, nullable=False)
    entry_charges_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    entry_reason_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="OPEN")  # OPEN | CLOSED_THESIS_BROKEN | CLOSED_MATURITY | CLOSED_DELISTED
    exit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    exit_charges_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    realized_pnl_inr: Mapped[float | None] = mapped_column(Float, nullable=True)
    latest_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    latest_price_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    mtm_return_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_rescored_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    thesis_status: Mapped[str] = mapped_column(String(32), nullable=False, default="INTACT")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)
