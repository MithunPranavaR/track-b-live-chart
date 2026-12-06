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
