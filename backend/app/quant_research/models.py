"""SQLAlchemy ORM models for Migration v16 — Quant Research Lab, Immutable Hypothesis Registry & Forward-Only Holdout."""
from __future__ import annotations

from datetime import date, datetime, timezone
from uuid import uuid4

from sqlalchemy import Boolean, Date, DateTime, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.storage.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return uuid4().hex


class QuantHypothesisRegistry(Base):
    """Immutable, append-audited pre-registered hypothesis registry (logs winners AND failures)."""

    __tablename__ = "quant_hypothesis_registry"
    __table_args__ = (
        UniqueConstraint("hypothesis_code", "version", name="uq_qhr_code_version"),
        Index("ix_qhr_category_verdict", "category", "latest_verdict"),
    )

    hypothesis_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    hypothesis_code: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(24), nullable=False, default="1.0.0")
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    category: Mapped[str] = mapped_column(String(48), nullable=False)  # PRODUCTION_SCORE | METHOD_M01_M12 | RESEARCH_ONLY_ABLATION
    policy_scope: Mapped[str] = mapped_column(String(48), nullable=False)  # PRODUCTION_ACTIVE | RESEARCH_ONLY_POLICY_LOCKED | DATA_LIMITED
    direction_expected: Mapped[str] = mapped_column(String(24), nullable=False, default="POSITIVE")
    formula_spec: Mapped[str] = mapped_column(Text, nullable=False)
    spec_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    holdout_policy: Mapped[str] = mapped_column(
        String(64), nullable=False, default="DISCOVERY_BURNED_HOLDOUT_PLUS_FORWARD_GT_2026_12_04"
    )
    pre_registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    latest_experiment_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    latest_verdict: Mapped[str] = mapped_column(String(48), nullable=False, default="REGISTERED")
    times_tested: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    times_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")


class QuantExperimentRun(Base):
    """Immutable snapshot of a full stock-day decile / regime / cost-drag / parity experiment."""

    __tablename__ = "quant_experiment_runs"
    __table_args__ = (
        Index("ix_qer_type_created", "experiment_type", "created_at"),
    )

    experiment_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    experiment_type: Mapped[str] = mapped_column(String(48), nullable=False, default="STOCK_DAY_DECILE_STUDY")
    quant_version: Mapped[str] = mapped_column(String(24), nullable=False, default="1.0.0")
    git_commit_hash: Mapped[str] = mapped_column(String(48), nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    feature_version: Mapped[str] = mapped_column(String(48), nullable=False)
    dataset_min_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    dataset_max_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    total_stock_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    valid_stock_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_symbols: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_hypotheses_tested: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    purge_gap_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    walk_forward_folds: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    holdout_disclosure: Mapped[str] = mapped_column(Text, nullable=False)
    cost_profile_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    summary_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    regime_matrix_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    cost_drag_matrix_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    parity_audit_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class QuantDecileResult(Base):
    """Per-hypothesis, per-horizon, per-entry-basis cross-sectional decile & walk-forward outcome."""

    __tablename__ = "quant_decile_results"
    __table_args__ = (
        UniqueConstraint("experiment_id", "hypothesis_code", "horizon_days", "entry_basis", name="uq_qdr_exp_hyp_h_basis"),
        Index("ix_qdr_exp_h_basis", "experiment_id", "horizon_days", "entry_basis"),
    )

    result_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    experiment_id: Mapped[str] = mapped_column(String(36), nullable=False)
    hypothesis_code: Mapped[str] = mapped_column(String(64), nullable=False)
    factor_name: Mapped[str] = mapped_column(String(160), nullable=False)
    factor_group: Mapped[str] = mapped_column(String(48), nullable=False)
    policy_scope: Mapped[str] = mapped_column(String(48), nullable=False)
    horizon_days: Mapped[int] = mapped_column(Integer, nullable=False)  # 1, 3, 5
    entry_basis: Mapped[str] = mapped_column(String(32), nullable=False)  # CLOSE_TO_CLOSE | NEXT_OPEN_TO_CLOSE
    sample_stock_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sample_dates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Core cross-sectional spread metrics (Fama-MacBeth daily time-series with Newey-West HAC SEs)
    d1_mean_gross_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    d10_mean_gross_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    d10_minus_d1_gross_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    d10_minus_d1_net_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    d10_excess_nifty_gross_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    d10_excess_nifty_net_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    d10_excess_univ_gross_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    d10_hit_rate: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Clustered HAC statistics & multiple-testing controls
    newey_west_t_stat: Mapped[float | None] = mapped_column(Float, nullable=True)
    newey_west_p_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    ci_95_low_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ci_95_high_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    fdr_q_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    rank_ic_mean: Mapped[float | None] = mapped_column(Float, nullable=True)
    rank_ic_t_stat: Mapped[float | None] = mapped_column(Float, nullable=True)
    rank_ic_ir: Mapped[float | None] = mapped_column(Float, nullable=True)
    annualized_ls_sharpe: Mapped[float | None] = mapped_column(Float, nullable=True)
    deflated_sharpe_prob: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Purged walk-forward stability
    positive_folds_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_folds_count: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    verdict: Mapped[str] = mapped_column(String(48), nullable=False)
    data_caveat: Mapped[str | None] = mapped_column(Text, nullable=True)
    deciles_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    walk_forward_folds_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")


class QuantForwardPaperLog(Base):
    """Frozen Forward-Only Holdout Ledger: every nightly signal logged BEFORE T+1..T+5 outcomes exist."""

    __tablename__ = "quant_forward_paper_log"
    __table_args__ = (
        UniqueConstraint("signal_date", "symbol", name="uq_qfpl_date_sym"),
        Index("ix_qfpl_date_decile", "signal_date", "score_decile"),
        Index("ix_qfpl_status", "forward_status"),
    )

    log_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    scan_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    signal_date: Mapped[date] = mapped_column(Date, nullable=False)
    logged_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    is_clean_forward_holdout: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    instrument_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    terminal_state: Mapped[str] = mapped_column(String(40), nullable=False)
    production_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    score_decile: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1..10
    breakout_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    market_regime: Mapped[str | None] = mapped_column(String(32), nullable=True)
    entry_ref_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_5d_at_signal_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    rs_nifty_5d_at_signal_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    rvol_20d_at_signal: Mapped[float | None] = mapped_column(Float, nullable=True)
    delivery_ratio_at_signal: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_distance_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_to_r_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    method_flags_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    # Strictly forward-realized outcomes (filled ONLY once future sessions > signal_date arrive!)
    forward_status: Mapped[str] = mapped_column(String(32), nullable=False, default="AWAITING_OUTCOME")
    next_open_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_1d_gross_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_3d_gross_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_5d_gross_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_5d_open_to_close_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_5d_excess_nifty_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    ret_5d_net_upstox_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    reconciled_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# =============================================================================
# Migration v18: Track D — Point-in-Time Universe, Instrument Identity & Intraday Execution Audit
# =============================================================================


class PitInstrumentIdentityHistory(Base):
    """Effective-dated NSE instrument identity registry reconciling ISINs, renames, series & delistings."""

    __tablename__ = "pit_instrument_identity_history"
    __table_args__ = (
        UniqueConstraint(
            "identity_id",
            "historical_symbol",
            "event_type",
            "effective_from",
            name="uq_pit_inst_identity_eff",
        ),
        Index("ix_pit_inst_hist_sym", "historical_symbol"),
        Index("ix_pit_inst_cur_sym", "current_symbol"),
        Index("ix_pit_inst_isin", "isin"),
    )

    record_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    identity_id: Mapped[str] = mapped_column(String(64), nullable=False)  # Canonical ISIN or deterministic issuer UUID
    isin: Mapped[str | None] = mapped_column(String(24), nullable=True)
    current_symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    historical_symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    company_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    series: Mapped[str] = mapped_column(String(16), nullable=False, default="EQ")
    listing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    delisting_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    instrument_eligibility: Mapped[str] = mapped_column(String(40), nullable=False, default="ELIGIBLE_EQUITY")
    corporate_action_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_name: Mapped[str] = mapped_column(String(64), nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PitIndexMembershipHistory(Base):
    """Effective-dated constituent membership intervals for the exact 10 configured Nifty indices."""

    __tablename__ = "pit_index_membership_history"
    __table_args__ = (
        UniqueConstraint(
            "index_code",
            "identity_id",
            "effective_start_date",
            name="uq_pit_idx_member_interval",
        ),
        Index("ix_pit_idx_mem_code_dates", "index_code", "effective_start_date", "effective_end_date"),
        Index("ix_pit_idx_mem_sym", "symbol"),
    )

    membership_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    index_code: Mapped[str] = mapped_column(String(40), nullable=False)
    identity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    historical_symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    isin: Mapped[str | None] = mapped_column(String(24), nullable=True)
    company_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    effective_start_date: Mapped[date] = mapped_column(Date, nullable=False)
    effective_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)  # NULL = active as of 2026-12-04
    announcement_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    rebalance_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    change_reason: Mapped[str] = mapped_column(String(64), nullable=False, default="CURRENT_ANCHOR")
    verification_tier: Mapped[str] = mapped_column(String(48), nullable=False, default="OFFICIAL_REBALANCE_REPLAY")
    source_document_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PitIndexSessionReconciliation(Base):
    """Explicit per-index x per-session historical constituent reconciliation & research eligibility."""

    __tablename__ = "pit_index_session_reconciliation"
    __table_args__ = (
        UniqueConstraint("index_code", "trade_date", name="uq_pit_idx_sess_rec"),
        Index("ix_pit_idx_sess_date", "trade_date"),
    )

    rec_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    index_code: Mapped[str] = mapped_column(String(40), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    expected_constituent_count: Mapped[int] = mapped_column(Integer, nullable=False)
    resolved_constituent_count: Mapped[int] = mapped_column(Integer, nullable=False)
    active_with_price_bars_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    historical_removed_members_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    coverage_status: Mapped[str] = mapped_column(String(48), nullable=False)
    research_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    survivorship_risk_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")


class PitIntradayCoverageAudit(Base):
    """Per-symbol historical 15-minute OHLCV coverage, missing interval, duplicate & 1H aggregation audit."""

    __tablename__ = "pit_intraday_coverage_audit"
    __table_args__ = (
        UniqueConstraint("symbol", "interval", name="uq_pit_intraday_cov_sym"),
        Index("ix_pit_intraday_cov_status", "audit_status"),
    )

    audit_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    instrument_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    isin: Mapped[str | None] = mapped_column(String(24), nullable=True)
    interval: Mapped[str] = mapped_column(String(12), nullable=False, default="15m")
    provider_name: Mapped[str] = mapped_column(String(48), nullable=False, default="UPSTOX_V3_15M")
    min_session_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    max_session_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    sessions_with_bars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expected_sessions_in_window: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_bars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expected_bars_in_covered_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    missing_intervals: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_candles: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    invalid_ohlc_bars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    valid_1h_bars_built: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    incomplete_1h_bars_flagged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    coverage_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    timestamp_convention: Mapped[str] = mapped_column(String(64), nullable=False, default="IST_BAR_START_0915_TO_1515")
    audit_status: Mapped[str] = mapped_column(String(32), nullable=False, default="NOT_AVAILABLE")
    source_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PitIntradayExecutionRun(Base):
    """Reproducible genuine 15-minute ORB/VWAP execution simulation & daily-vs-15m parity audit run."""

    __tablename__ = "pit_intraday_execution_runs"
    __table_args__ = (
        Index("ix_pit_exec_runs_created", "created_at"),
    )

    run_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    strategy_name: Mapped[str] = mapped_column(String(64), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    symbols_tested: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sessions_evaluated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_signals: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    filled_trades: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    partial_fills: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unfilled_orders: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    same_candle_ambiguous_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    gap_through_stop_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    circuit_halt_skips: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    gross_return_mean_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_return_mean_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_cost_drag_bps: Mapped[float | None] = mapped_column(Float, nullable=True)
    win_rate_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    profit_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_drawdown_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    daily_approx_gross_mean_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    daily_approx_net_mean_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    execution_parity_gap_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    fill_precision_label: Mapped[str] = mapped_column(
        String(64), nullable=False, default="APPROXIMATE_15M_CONSERVATIVE_STOP_FIRST"
    )
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    summary_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    trades_sample_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class TrackESwingExperiment(Base):
    """Immutable Track E Multi-Day (1-5 Session) Swing Execution & Portfolio Validation experiment record."""

    __tablename__ = "track_e_swing_experiments"
    __table_args__ = (
        Index("ix_track_e_exp_created", "created_at"),
        Index("ix_track_e_exp_hyp_tier", "hypothesis_code", "coverage_tier", "cost_scenario"),
    )

    experiment_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    batch_run_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="SWING_1_TO_5_SESSION")
    hypothesis_code: Mapped[str] = mapped_column(String(64), nullable=False)
    hypothesis_title: Mapped[str] = mapped_column(String(256), nullable=False)
    entry_methodology: Mapped[str] = mapped_column(String(256), nullable=False)
    coverage_tier: Mapped[str] = mapped_column(String(48), nullable=False)
    cost_scenario: Mapped[str] = mapped_column(String(24), nullable=False)  # BASE or CONSERVATIVE
    broker_profile: Mapped[str] = mapped_column(String(24), nullable=False, default="UPSTOX")
    initial_capital_inr: Mapped[float] = mapped_column(Float, nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    symbols_eligible: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_candidates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    filled_trades: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    partial_fills: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unfilled_orders: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_portfolio_constraints: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    avg_holding_sessions: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    gross_return_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    net_return_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    benchmark_nifty_net_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    excess_vs_nifty_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    statutory_cost_total_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    friction_cost_total_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    win_rate_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    profit_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    expectancy_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    expectancy_r: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    max_drawdown_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    avg_capital_utilization_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    turnover_multiple: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    newey_west_t_stat: Mapped[float | None] = mapped_column(Float, nullable=True)
    newey_west_p_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    fdr_q_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    deflated_sharpe_prob: Mapped[float | None] = mapped_column(Float, nullable=True)
    bootstrap_p_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    engineering_verdict: Mapped[str] = mapped_column(String(32), nullable=False, default="ENGINEERING_GO")
    trading_edge_verdict: Mapped[str] = mapped_column(String(48), nullable=False, default="TRADING_EDGE_NO_GO")
    git_commit_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    summary_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class TrackESwingTrade(Base):
    """Auditable multi-day 1-5 session trade ledger (signal/trigger/order/fill/exit timestamps & full costs)."""

    __tablename__ = "track_e_swing_trades"
    __table_args__ = (
        Index("ix_track_e_trades_exp", "experiment_id"),
        Index("ix_track_e_trades_sym_date", "symbol", "entry_date"),
    )

    trade_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    experiment_id: Mapped[str] = mapped_column(String(36), nullable=False)
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    sector_bucket: Mapped[str] = mapped_column(String(64), nullable=False, default="UNCLASSIFIED")
    signal_date: Mapped[date] = mapped_column(Date, nullable=False)
    signal_timestamp_ist: Mapped[str] = mapped_column(String(64), nullable=False)
    trigger_timestamp_ist: Mapped[str] = mapped_column(String(64), nullable=False)
    order_timestamp_ist: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False)
    exit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    exit_timestamp_ist: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fill_status: Mapped[str] = mapped_column(String(64), nullable=False)  # FULL_FILL, PARTIAL_FILL, UNFILLED_*, CIRCUIT_SKIP, REJECTED_*
    execution_data_basis: Mapped[str] = mapped_column(String(64), nullable=False)  # GENUINE_15M_INTRADAY or EXECUTION_FALLBACK_DAILY_OHLC_CONSERVATIVE
    requested_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    filled_qty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    raw_entry_price: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    effective_entry_price: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    stop_price: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    target_price: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    raw_exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    effective_exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    holding_sessions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    overnight_gaps_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    exit_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    same_candle_ambiguous: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    corporate_action_during_hold: Mapped[str | None] = mapped_column(String(128), nullable=True)
    cash_dividend_tsr_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    settlement_type: Mapped[str] = mapped_column(String(32), nullable=False, default="CNC_DELIVERY_OVERNIGHT")
    statutory_cost_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    friction_cost_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    gross_pnl_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    net_pnl_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    net_r_multiple: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")


class TrackEPortfolioEquityPoint(Base):
    """Daily mark-to-market portfolio equity, cash utilization, open risk & drawdown curve."""

    __tablename__ = "track_e_portfolio_equity"
    __table_args__ = (
        UniqueConstraint("experiment_id", "trade_date", name="uq_track_e_eq_exp_date"),
        Index("ix_track_e_eq_exp", "experiment_id"),
    )

    point_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    experiment_id: Mapped[str] = mapped_column(String(36), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    equity_inr: Mapped[float] = mapped_column(Float, nullable=False)
    cash_inr: Mapped[float] = mapped_column(Float, nullable=False)
    deployed_inr: Mapped[float] = mapped_column(Float, nullable=False)
    utilization_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    open_positions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    open_risk_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    daily_return_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    realized_pnl_cum_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    unrealized_pnl_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    drawdown_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    benchmark_nifty_equity_inr: Mapped[float] = mapped_column(Float, nullable=False)
    daily_turnover_inr: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
