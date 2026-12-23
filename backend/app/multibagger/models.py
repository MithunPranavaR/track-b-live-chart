"""Isolated PostgreSQL ORM Models for Multibagger Lab (`mb_*`, Migration v26).

STRICT INVARIANTS:
- Isolated from all `nse_swing_*` and `rf_*` tables.
- Canonical company identity is keyed by stable `company_id` / ISIN (never raw ticker symbol alone).
- Every historical filing & corporate event stores `broadcast_date` / `broadcast_timestamp_utc` so
  downstream point-in-time queries ALWAYS filter by public availability, never by `event_date`.
- `mb_wealth_cohorts` and `mb_audit_runs` are append-only (new runs persist new snapshots).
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


class MbCompanyMaster(Base):
    """Canonical NSE company identity master (Mainboard, SME, Delisted, Suspended, Merged)."""

    __tablename__ = "mb_company_master"
    __table_args__ = (
        UniqueConstraint("isin", name="uq_mb_company_isin"),
        Index("ix_mb_company_symbol", "current_symbol"),
        Index("ix_mb_company_segment_status", "listing_segment", "status"),
    )

    company_id: Mapped[str] = mapped_column(String(48), primary_key=True)  # Canonical stable ID (e.g. ISIN or DL:<sym>)
    isin: Mapped[str | None] = mapped_column(String(20), nullable=True)
    current_symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    legal_name: Mapped[str] = mapped_column(String(220), nullable=False)
    historical_symbols_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    historical_names_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    listing_segment: Mapped[str] = mapped_column(String(24), nullable=False, default="MAINBOARD")  # MAINBOARD | SME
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
    # SYMBOL_CHANGE | NAME_CHANGE | MERGER | DEMERGER | DELISTING | SUSPENSION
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
    # UPSTOX_SPLIT_BONUS_ADJUSTED | NSE_BHAVCOPY_RAW
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_id: Mapped[str] = mapped_column(String(48), nullable=False, default="upstox_v3_daily")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class MbCorporateAction(Base):
    """Official NSE corporate actions with proven Upstox-vs-BhavCopy adjustment flags (zero double-adjustment)."""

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
    # SPLIT | BONUS | CASH_DIVIDEND | SPECIAL_DIVIDEND | RIGHTS | DEMERGER | MERGER | OTHER
    subject_raw: Mapped[str] = mapped_column(Text, nullable=False)
    subject_hash: Mapped[str] = mapped_column(String(32), nullable=False)
    ratio_numerator: Mapped[float | None] = mapped_column(Float, nullable=True)  # e.g., 2.0 for 1:2 split (1 old -> 2 new)
    ratio_denominator: Mapped[float | None] = mapped_column(Float, nullable=True)  # e.g., 1.0 for 1:2 split
    cash_amount_per_share: Mapped[float | None] = mapped_column(Float, nullable=True)
    rights_offer_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    face_value_after: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Proven adjustment status against raw BhavCopy vs Upstox V3:
    included_in_upstox_price: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verified_against_bhavcopy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    bhavcopy_vs_upstox_proof_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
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
    # FINANCIAL_RESULT_LEGACY | INTEGRATED_FILING_FINANCIAL | SHAREHOLDING_PATTERN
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
    """Append-only Multibagger Lab step audit runs (never overwrites prior versions)."""

    __tablename__ = "mb_audit_runs"
    __table_args__ = (Index("ix_mb_audit_step_created", "step_code", "created_at"),)

    run_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    step_code: Mapped[str] = mapped_column(String(32), nullable=False)  # STEP_1_BENCHMARK_AUDIT | STEP_1_FULL_UNIVERSE ...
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
    # WINDOW_A_2021_TO_2026_EXACT_5Y | WINDOW_B_TRAILING_EXACT_5Y | MONTHLY_2021_EXACT_5Y | EARLIER_5Y_2016_2021 | INFO_ONLY_2021_TO_LATEST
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
    # TERMINAL_5X_PLUS | FIVE_YEAR_PATH_5X | NONE | INFO_ONLY_NON_5Y
    terminal_tier: Mapped[str] = mapped_column(String(32), nullable=False)
    tax_basis_label: Mapped[str] = mapped_column(String(48), nullable=False, default="PRE_TAX_NET_OF_CHARGES")
    status_code: Mapped[str] = mapped_column(String(32), nullable=False, default="COMPLETE")
    audit_detail_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
