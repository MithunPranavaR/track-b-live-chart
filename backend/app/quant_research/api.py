"""FastAPI Router for the Quantitative Research Laboratory (`/api/nse-swing/quant-lab`).

Read-only analytical & audit endpoints (plus explicit idempotent snapshot/reconcile for the
Frozen Forward-Only Paper Signal Log). ZERO live broker order routes; NEVER mutates production scoring weights.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import asc, desc, func, select

from app.quant_research import (
    BURNED_HISTORICAL_CUTOFF,
    FROZEN_FORWARD_HOLDOUT_START,
    QUANT_RESEARCH_VERSION,
)
from app.quant_research.decile_engine import (
    compute_cost_drag_matrix,
    reconcile_forward_paper_outcomes,
    run_stock_day_decile_study,
    snapshot_forward_paper_log,
)
from app.quant_research.delivery_backfill import (
    build_501_delivery_coverage_matrix_and_verify,
    compute_delivery_intelligence_features,
)
from app.quant_research.models import (
    QuantDecileResult,
    QuantExperimentRun,
    QuantForwardPaperLog,
    QuantHypothesisRegistry,
    TrackEPortfolioEquityPoint,
    TrackESwingExperiment,
    TrackESwingTrade,
)
from app.services.nse_swing.cache_service import nse_swing_cache
from app.services.nse_swing.models import (
    NseSwingDailyDelivery,
    NseSwingDailyStockBar,
    NseSwingInstrument,
)
from app.storage.database import SessionLocal

router = APIRouter()


def _cached_json(
    request: Request,
    _response: Response,
    *,
    key: str,
    tags: list[str],
    ttl_seconds: int,
    builder: Any,
) -> Any:
    return nse_swing_cache.build_http_response(
        request,
        "quant_lab",
        {"key": key, "v": QUANT_RESEARCH_VERSION},
        builder,
        tags=set(tags),
    )


def _latest_experiment(session: Any) -> QuantExperimentRun | None:
    return session.scalar(
        select(QuantExperimentRun)
        .where(
            QuantExperimentRun.experiment_type.in_(
                ["STOCK_DAY_DECILE_STUDY", "PIT_UNIVERSE_DECILE_STUDY"]
            )
        )
        .order_by(desc(QuantExperimentRun.created_at))
        .limit(1)
    )


@router.get("/overview")
def get_quant_lab_overview(request: Request, response: Response) -> Any:
    def _build() -> dict[str, Any]:
        with SessionLocal() as s:
            exp = _latest_experiment(s)
            hyp_total = s.scalar(select(func.count(QuantHypothesisRegistry.hypothesis_id))) or 0
            fwd_total = s.scalar(select(func.count(QuantForwardPaperLog.log_id))) or 0
            fwd_dates = s.scalar(select(func.count(func.distinct(QuantForwardPaperLog.signal_date)))) or 0
            fwd_reconciled = (
                s.scalar(
                    select(func.count(QuantForwardPaperLog.log_id)).where(
                        QuantForwardPaperLog.forward_status == "RECONCILED"
                    )
                )
                or 0
            )
            if exp is None:
                return {
                    "quant_version": QUANT_RESEARCH_VERSION,
                    "has_experiment": False,
                    "burned_historical_cutoff": BURNED_HISTORICAL_CUTOFF.isoformat(),
                    "frozen_forward_holdout_start": FROZEN_FORWARD_HOLDOUT_START.isoformat(),
                    "hypotheses_registered": hyp_total,
                    "forward_log_rows": fwd_total,
                    "forward_log_sessions": fwd_dates,
                    "forward_log_reconciled": fwd_reconciled,
                }
            summary = json.loads(exp.summary_json or "{}")
            parity = json.loads(exp.parity_audit_json or "{}")
            return {
                "quant_version": exp.quant_version,
                "has_experiment": True,
                "experiment_id": exp.experiment_id,
                "git_commit_hash": exp.git_commit_hash,
                "config_hash": exp.config_hash,
                "feature_version": exp.feature_version,
                "dataset_min_date": exp.dataset_min_date.isoformat() if exp.dataset_min_date else None,
                "dataset_max_date": exp.dataset_max_date.isoformat() if exp.dataset_max_date else None,
                "total_stock_days": exp.total_stock_days,
                "valid_stock_days": exp.valid_stock_days,
                "total_sessions": exp.total_sessions,
                "total_symbols": exp.total_symbols,
                "total_hypotheses_tested": exp.total_hypotheses_tested,
                "purge_gap_sessions": exp.purge_gap_sessions,
                "walk_forward_folds": exp.walk_forward_folds,
                "holdout_disclosure": exp.holdout_disclosure,
                "burned_historical_cutoff": BURNED_HISTORICAL_CUTOFF.isoformat(),
                "frozen_forward_holdout_start": FROZEN_FORWARD_HOLDOUT_START.isoformat(),
                "cost_profile_100k": json.loads(exp.cost_profile_json or "{}"),
                "data_depth_audit": summary.get("data_depth_audit") or {},
                "verdict_counts_5d_c2c": summary.get("verdict_counts_5d_close_to_close") or {},
                "verdict_counts_5d_o2c": summary.get("verdict_counts_5d_next_open_to_close") or {},
                "parity_summary": {
                    "as_of_date": parity.get("as_of_date"),
                    "stocks_audited": parity.get("stocks_audited", 0),
                    "stocks_exact_parity": parity.get("stocks_exact_parity", 0),
                    "max_abs_diffs": parity.get("max_abs_diffs") or {},
                },
                "hypotheses_registered": hyp_total,
                "forward_log": {
                    "total_rows": fwd_total,
                    "distinct_sessions": fwd_dates,
                    "reconciled_rows": fwd_reconciled,
                    "awaiting_rows": max(0, fwd_total - fwd_reconciled),
                },
                "created_at": exp.created_at.isoformat(),
            }

    return _cached_json(
        request,
        response,
        key="quant_lab:overview",
        tags=["quant_lab"],
        ttl_seconds=300,
        builder=_build,
    )


@router.get("/deciles")
def get_quant_lab_deciles(
    request: Request,
    response: Response,
    horizon: int = Query(5, ge=1, le=5),
    entry_basis: str = Query("CLOSE_TO_CLOSE"),
    group: str = Query("ALL"),
) -> Any:
    if horizon not in {1, 3, 5}:
        raise HTTPException(status_code=400, detail="horizon must be 1, 3, or 5")
    eb = entry_basis.upper()
    if eb not in {"CLOSE_TO_CLOSE", "NEXT_OPEN_TO_CLOSE"}:
        raise HTTPException(status_code=400, detail="entry_basis must be CLOSE_TO_CLOSE or NEXT_OPEN_TO_CLOSE")

    def _build() -> dict[str, Any]:
        with SessionLocal() as s:
            exp = _latest_experiment(s)
            if exp is None:
                return {"experiment_id": None, "horizon": horizon, "entry_basis": eb, "rows": []}
            stmt = (
                select(QuantDecileResult)
                .where(
                    QuantDecileResult.experiment_id == exp.experiment_id,
                    QuantDecileResult.horizon_days == horizon,
                    QuantDecileResult.entry_basis == eb,
                )
                .order_by(QuantDecileResult.hypothesis_code.asc())
            )
            if group != "ALL":
                stmt = stmt.where(QuantDecileResult.factor_group == group)
            rows = s.scalars(stmt).all()
            return {
                "experiment_id": exp.experiment_id,
                "horizon": horizon,
                "entry_basis": eb,
                "count": len(rows),
                "rows": [
                    {
                        "hypothesis_code": r.hypothesis_code,
                        "factor_name": r.factor_name,
                        "factor_group": r.factor_group,
                        "policy_scope": r.policy_scope,
                        "sample_stock_days": r.sample_stock_days,
                        "sample_dates": r.sample_dates,
                        "d1_mean_gross_pct": r.d1_mean_gross_pct,
                        "d10_mean_gross_pct": r.d10_mean_gross_pct,
                        "d10_minus_d1_gross_pct": r.d10_minus_d1_gross_pct,
                        "d10_minus_d1_net_pct": r.d10_minus_d1_net_pct,
                        "d10_excess_nifty_gross_pct": r.d10_excess_nifty_gross_pct,
                        "d10_excess_nifty_net_pct": r.d10_excess_nifty_net_pct,
                        "d10_excess_univ_gross_pct": r.d10_excess_univ_gross_pct,
                        "d10_hit_rate": r.d10_hit_rate,
                        "newey_west_t_stat": r.newey_west_t_stat,
                        "newey_west_p_value": r.newey_west_p_value,
                        "ci_95_low_pct": r.ci_95_low_pct,
                        "ci_95_high_pct": r.ci_95_high_pct,
                        "fdr_q_value": r.fdr_q_value,
                        "rank_ic_mean": r.rank_ic_mean,
                        "rank_ic_t_stat": r.rank_ic_t_stat,
                        "rank_ic_ir": r.rank_ic_ir,
                        "annualized_ls_sharpe": r.annualized_ls_sharpe,
                        "deflated_sharpe_prob": r.deflated_sharpe_prob,
                        "positive_folds_count": r.positive_folds_count,
                        "total_folds_count": r.total_folds_count,
                        "verdict": r.verdict,
                        "data_caveat": r.data_caveat,
                        "deciles": json.loads(r.deciles_json or "[]"),
                        "walk_forward_folds": json.loads(r.walk_forward_folds_json or "[]"),
                    }
                    for r in rows
                ],
            }

    return _cached_json(
        request,
        response,
        key=f"quant_lab:deciles:{horizon}:{eb}:{group}",
        tags=["quant_lab"],
        ttl_seconds=300,
        builder=_build,
    )


@router.get("/regime-matrix")
def get_quant_lab_regime_matrix(request: Request, response: Response) -> Any:
    def _build() -> dict[str, Any]:
        with SessionLocal() as s:
            exp = _latest_experiment(s)
            if exp is None:
                return {"experiment_id": None, "rows": []}
            return {
                "experiment_id": exp.experiment_id,
                "india_vix_note": "India VIX feed is NOT_CONFIGURED; Nifty 50 20D realized annualized volatility quartiles are used transparently as proxy.",
                "rows": json.loads(exp.regime_matrix_json or "[]"),
            }

    return _cached_json(
        request,
        response,
        key="quant_lab:regime_matrix",
        tags=["quant_lab"],
        ttl_seconds=300,
        builder=_build,
    )


@router.get("/cost-drag")
def get_quant_lab_cost_drag(request: Request, response: Response) -> Any:
    def _build() -> dict[str, Any]:
        with SessionLocal() as s:
            exp = _latest_experiment(s)
            if exp is not None and exp.cost_drag_matrix_json:
                return json.loads(exp.cost_drag_matrix_json)
        return compute_cost_drag_matrix(BURNED_HISTORICAL_CUTOFF)

    return _cached_json(
        request,
        response,
        key="quant_lab:cost_drag",
        tags=["quant_lab"],
        ttl_seconds=600,
        builder=_build,
    )


@router.get("/hypotheses")
def get_quant_lab_hypotheses(request: Request, response: Response) -> Any:
    def _build() -> dict[str, Any]:
        with SessionLocal() as s:
            rows = s.scalars(
                select(QuantHypothesisRegistry).order_by(QuantHypothesisRegistry.hypothesis_code.asc())
            ).all()
            return {
                "count": len(rows),
                "immutable_policy": "Pre-registered hypotheses (including all failures) are permanently retained and never silently deleted.",
                "rows": [
                    {
                        "hypothesis_id": r.hypothesis_id,
                        "hypothesis_code": r.hypothesis_code,
                        "version": r.version,
                        "title": r.title,
                        "category": r.category,
                        "policy_scope": r.policy_scope,
                        "direction_expected": r.direction_expected,
                        "formula_spec": r.formula_spec,
                        "spec_sha256": r.spec_sha256,
                        "holdout_policy": r.holdout_policy,
                        "pre_registered_at": r.pre_registered_at.isoformat(),
                        "latest_experiment_id": r.latest_experiment_id,
                        "latest_verdict": r.latest_verdict,
                        "times_tested": r.times_tested,
                        "times_failed": r.times_failed,
                        "summary": json.loads(r.summary_json or "{}"),
                    }
                    for r in rows
                ],
            }

    return _cached_json(
        request,
        response,
        key="quant_lab:hypotheses",
        tags=["quant_lab"],
        ttl_seconds=300,
        builder=_build,
    )


@router.get("/parity-audit")
def get_quant_lab_parity_audit(request: Request, response: Response) -> Any:
    def _build() -> dict[str, Any]:
        with SessionLocal() as s:
            exp = _latest_experiment(s)
            if exp is None:
                return {"experiment_id": None, "stocks_audited": 0, "rows": []}
            return json.loads(exp.parity_audit_json or "{}")

    return _cached_json(
        request,
        response,
        key="quant_lab:parity_audit",
        tags=["quant_lab"],
        ttl_seconds=300,
        builder=_build,
    )


@router.get("/forward-log")
def get_quant_lab_forward_log(
    request: Request,
    response: Response,
    decile: int | None = Query(None, ge=1, le=10),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=5, le=100),
) -> Any:
    def _build() -> dict[str, Any]:
        with SessionLocal() as s:
            stmt = select(QuantForwardPaperLog)
            cnt_stmt = select(func.count(QuantForwardPaperLog.log_id))
            if decile is not None:
                stmt = stmt.where(QuantForwardPaperLog.score_decile == decile)
                cnt_stmt = cnt_stmt.where(QuantForwardPaperLog.score_decile == decile)
            total = s.scalar(cnt_stmt) or 0
            rows = s.scalars(
                stmt.order_by(
                    desc(QuantForwardPaperLog.signal_date),
                    desc(QuantForwardPaperLog.production_score),
                    QuantForwardPaperLog.symbol.asc(),
                )
                .offset((page - 1) * page_size)
                .limit(page_size)
            ).all()
            return {
                "frozen_holdout_start": FROZEN_FORWARD_HOLDOUT_START.isoformat(),
                "total": total,
                "page": page,
                "page_size": page_size,
                "rows": [
                    {
                        "log_id": r.log_id,
                        "signal_date": r.signal_date.isoformat(),
                        "logged_at_utc": r.logged_at_utc.isoformat(),
                        "is_clean_forward_holdout": r.is_clean_forward_holdout,
                        "symbol": r.symbol,
                        "terminal_state": r.terminal_state,
                        "production_score": r.production_score,
                        "score_decile": r.score_decile,
                        "breakout_type": r.breakout_type,
                        "market_regime": r.market_regime,
                        "entry_ref_close": r.entry_ref_close,
                        "ret_5d_at_signal_pct": r.ret_5d_at_signal_pct,
                        "rs_nifty_5d_at_signal_pct": r.rs_nifty_5d_at_signal_pct,
                        "rvol_20d_at_signal": r.rvol_20d_at_signal,
                        "stop_distance_pct": r.stop_distance_pct,
                        "cost_to_r_pct": r.cost_to_r_pct,
                        "forward_status": r.forward_status,
                        "ret_1d_gross_pct": r.ret_1d_gross_pct,
                        "ret_3d_gross_pct": r.ret_3d_gross_pct,
                        "ret_5d_gross_pct": r.ret_5d_gross_pct,
                        "ret_5d_excess_nifty_pct": r.ret_5d_excess_nifty_pct,
                        "ret_5d_net_upstox_pct": r.ret_5d_net_upstox_pct,
                    }
                    for r in rows
                ],
            }

    return _cached_json(
        request,
        response,
        key=f"quant_lab:forward_log:{decile}:{page}:{page_size}",
        tags=["quant_lab", "forward_log"],
        ttl_seconds=120,
        builder=_build,
    )


@router.post("/forward-log/snapshot")
def post_snapshot_forward_log() -> dict[str, Any]:
    """Snapshot the latest scan into the frozen forward-only holdout log & reconcile any matured rows."""
    with SessionLocal() as s:
        snap = snapshot_forward_paper_log(s)
        rec = reconcile_forward_paper_outcomes(s)
    nse_swing_cache.invalidate_tags(["quant_lab", "forward_log"])
    return {"snapshot": snap, "reconciliation": rec}


@router.post("/run-decile-study")
def post_run_decile_study() -> dict[str, Any]:
    """Run a fresh immutable stock-day decile experiment and persist to PostgreSQL."""
    with SessionLocal() as s:
        res = run_stock_day_decile_study(s)
    nse_swing_cache.invalidate_tags(["quant_lab"])
    return res


@router.get("/delivery-coverage")
def get_quant_lab_delivery_coverage(request: Request, response: Response) -> Any:
    """Return Track B 501-stock historical NSE delivery coverage matrix, 10 raw-CSV checks & H09/H16 before-vs-after runs."""
    matrix_path = Path(__file__).resolve().parents[3] / "docs" / "nse_swing" / "DELIVERY_COVERAGE_MATRIX_501.json"

    def _serialize_decile_row(r: QuantDecileResult, exp: QuantExperimentRun) -> dict[str, Any]:
        sum_j = json.loads(exp.summary_json or "{}")
        dd = sum_j.get("data_depth_audit") or {}
        return {
            "experiment_id": exp.experiment_id,
            "created_at": exp.created_at.isoformat(),
            "delivery_sessions_available": dd.get("delivery_sessions_available"),
            "delivery_min_date": dd.get("delivery_min_date"),
            "delivery_max_date": dd.get("delivery_max_date"),
            "horizon_days": r.horizon_days,
            "entry_basis": r.entry_basis,
            "sample_dates": r.sample_dates,
            "sample_stock_days": r.sample_stock_days,
            "d1_mean_gross_pct": r.d1_mean_gross_pct,
            "d10_mean_gross_pct": r.d10_mean_gross_pct,
            "d10_minus_d1_gross_pct": r.d10_minus_d1_gross_pct,
            "d10_excess_nifty_gross_pct": r.d10_excess_nifty_gross_pct,
            "d10_excess_nifty_net_pct": r.d10_excess_nifty_net_pct,
            "d10_hit_rate": r.d10_hit_rate,
            "newey_west_t_stat": r.newey_west_t_stat,
            "newey_west_p_value": r.newey_west_p_value,
            "fdr_q_value": r.fdr_q_value,
            "rank_ic_mean": r.rank_ic_mean,
            "deflated_sharpe_prob": r.deflated_sharpe_prob,
            "positive_folds_count": r.positive_folds_count,
            "total_folds_count": r.total_folds_count,
            "verdict": r.verdict,
            "policy_scope": r.policy_scope,
            "data_caveat": r.data_caveat,
            "folds": json.loads(r.walk_forward_folds_json or "[]"),
        }

    def _build() -> dict[str, Any]:
        with SessionLocal() as s:
            if matrix_path.exists():
                mat = json.loads(matrix_path.read_text(encoding="utf-8"))
            else:
                mat = build_501_delivery_coverage_matrix_and_verify(s, verify_live_samples=False)

            exps = s.scalars(
                select(QuantExperimentRun).order_by(asc(QuantExperimentRun.created_at))
            ).all()
            exp_by_id = {e.experiment_id: e for e in exps}

            def _history_for(hyp_code: str) -> list[dict[str, Any]]:
                out: list[dict[str, Any]] = []
                for e in exps:
                    rows = s.scalars(
                        select(QuantDecileResult).where(
                            QuantDecileResult.experiment_id == e.experiment_id,
                            QuantDecileResult.hypothesis_code == hyp_code,
                            QuantDecileResult.horizon_days == 5,
                        )
                    ).all()
                    for r in rows:
                        out.append(_serialize_decile_row(r, e))
                return out

            h09_history = _history_for("H09_M05_DELIVERY_RATIO_20D")
            h16_history = _history_for("H16_M11_PROMOTER_SAST_PIT_BUY")

            # Include full 501 rows summary + top partial gaps so UI stays fast
            all_rows = mat.get("rows") or []
            partial_gaps = [r for r in all_rows if r.get("status") == "PARTIAL_GAPS"]
            partial_gaps.sort(key=lambda x: x.get("coverage_pct", 0.0))

            return {
                "summary": {k: v for k, v in mat.items() if k not in {"rows", "independent_verification_samples"}},
                "independent_verification_samples": mat.get("independent_verification_samples") or [],
                "partial_gap_stocks": partial_gaps[:40],
                "total_rows_in_matrix": len(all_rows),
                "experiments_count": len(exps),
                "experiments_timeline": [
                    {
                        "experiment_id": e.experiment_id,
                        "created_at": e.created_at.isoformat(),
                        "total_sessions": e.total_sessions,
                        "valid_stock_days": e.valid_stock_days,
                        "delivery_sessions_available": (json.loads(e.summary_json or "{}").get("data_depth_audit") or {}).get(
                            "delivery_sessions_available"
                        ),
                    }
                    for e in exps
                ],
                "h09_before_after": h09_history,
                "h16_before_after": h16_history,
            }

    return _cached_json(
        request,
        response,
        key="quant_lab:delivery_coverage",
        tags=["quant_lab", "delivery"],
        ttl_seconds=300,
        builder=_build,
    )


@router.get("/delivery-features/{symbol}")
def get_quant_lab_delivery_features(
    symbol: str,
    request: Request,
    response: Response,
    as_of_date: date | None = Query(None),
) -> Any:
    """Zero-lookahead Track B Delivery Intelligence Features for a single NSE symbol."""
    sym_u = symbol.strip().upper()

    def _build() -> dict[str, Any]:
        with SessionLocal() as s:
            inst = s.scalar(
                select(NseSwingInstrument).where(func.upper(NseSwingInstrument.trading_symbol) == sym_u)
            )
            if inst is None:
                raise HTTPException(status_code=404, detail=f"Symbol '{sym_u}' not found in 501-stock universe")

            bar_rows = s.execute(
                select(
                    NseSwingDailyStockBar.trade_date,
                    NseSwingDailyStockBar.close,
                    NseSwingDailyStockBar.volume,
                )
                .where(
                    NseSwingDailyStockBar.instrument_id == inst.id,
                    NseSwingDailyStockBar.interval == "1d",
                )
                .order_by(NseSwingDailyStockBar.trade_date.asc())
            ).all()
            if not bar_rows:
                return {"symbol": sym_u, "status": "NOT_EVALUABLE", "available": False}

            target_d = as_of_date or bar_rows[-1][0]
            bars = [{"trade_date": r[0], "close": float(r[1]), "volume": int(r[2] or 0)} for r in bar_rows]
            deliv_rows = s.execute(
                select(
                    NseSwingDailyDelivery.trade_date,
                    NseSwingDailyDelivery.delivery_pct,
                    NseSwingDailyDelivery.deliverable_quantity,
                    NseSwingDailyDelivery.total_traded_quantity,
                ).where(NseSwingDailyDelivery.instrument_id == inst.id)
            ).all()
            deliv_map = {
                r[0]: {
                    "delivery_pct": float(r[1]) if r[1] is not None else None,
                    "deliverable_quantity": int(r[2] or 0),
                    "total_traded_quantity": int(r[3] or 0),
                }
                for r in deliv_rows
            }
            feats = compute_delivery_intelligence_features(bars, deliv_map, target_d)
            feats["symbol"] = sym_u
            feats["total_delivery_sessions_stored"] = len(deliv_map)
            return feats

    return _cached_json(
        request,
        response,
        key=f"quant_lab:delivery_features:{sym_u}:{as_of_date.isoformat() if as_of_date else 'latest'}",
        tags=["quant_lab", "delivery"],
        ttl_seconds=300,
        builder=_build,
    )


@router.get("/track-d-integrity")
def get_quant_lab_track_d_integrity(request: Request, response: Response) -> Any:
    """Serve Track D Point-in-Time 10-Index Coverage, Instrument Identity Master, 15m Coverage,
    ORB/VWAP Execution Parity, Corporate-Action Audit & Before-vs-After PIT Backtest Comparison."""
    docs_dir = Path(__file__).resolve().parents[3] / "docs" / "nse_swing"

    def _load_json(fname: str) -> dict[str, Any] | None:
        p = docs_dir / fname
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _build() -> dict[str, Any]:
        pit_mat = _load_json("PIT_CONSTITUENT_COVERAGE_MATRIX.json") or {}
        inst_aud = _load_json("INSTRUMENT_IDENTITY_MAPPING_AUDIT.json") or {}
        intraday_mat = _load_json("INTRADAY_15M_COVERAGE_MATRIX.json") or {}
        orb_parity = _load_json("ORB_VWAP_EXECUTION_PARITY_REPORT.json") or {}
        ca_audit = _load_json("TRACK_D_CORPORATE_ACTION_ADJUSTMENT_AUDIT.json") or {}

        with SessionLocal() as s:
            # Build Before (latest non-PIT Exp) vs After (latest PIT Exp) 5D NextOpen->Close comparison across all 22 hypotheses!
            exps = s.scalars(select(QuantExperimentRun).order_by(asc(QuantExperimentRun.created_at))).all()
            non_pit_exp = next((e for e in reversed(exps) if e.experiment_type == "STOCK_DAY_DECILE_STUDY"), None)
            pit_exp = next((e for e in reversed(exps) if e.experiment_type == "PIT_UNIVERSE_DECILE_STUDY"), None)

            pit_comparison: list[dict[str, Any]] = []
            if non_pit_exp and pit_exp:
                def _load_5d_map(eid: str) -> dict[str, QuantDecileResult]:
                    return {
                        r.hypothesis_code: r
                        for r in s.scalars(
                            select(QuantDecileResult).where(
                                QuantDecileResult.experiment_id == eid,
                                QuantDecileResult.horizon_days == 5,
                                QuantDecileResult.entry_basis == "NEXT_OPEN_TO_CLOSE",
                            )
                        ).all()
                    }

                b_map = _load_5d_map(non_pit_exp.experiment_id)
                a_map = _load_5d_map(pit_exp.experiment_id)
                for code in sorted(set(b_map.keys()) & set(a_map.keys())):
                    br = b_map[code]
                    ar = a_map[code]
                    pit_comparison.append({
                        "hypothesis_code": code,
                        "factor_name": ar.factor_name,
                        "before_stock_days": br.sample_stock_days,
                        "after_stock_days": ar.sample_stock_days,
                        "before_d10_minus_d1_pct": br.d10_minus_d1_gross_pct,
                        "after_d10_minus_d1_pct": ar.d10_minus_d1_gross_pct,
                        "delta_spread_pct": round((ar.d10_minus_d1_gross_pct or 0.0) - (br.d10_minus_d1_gross_pct or 0.0), 4),
                        "before_nw_t": br.newey_west_t_stat,
                        "after_nw_t": ar.newey_west_t_stat,
                        "before_fdr_q": br.fdr_q_value,
                        "after_fdr_q": ar.fdr_q_value,
                        "before_ex_nifty_net_pct": br.d10_excess_nifty_net_pct,
                        "after_ex_nifty_net_pct": ar.d10_excess_nifty_net_pct,
                        "before_verdict": br.verdict,
                        "after_verdict": ar.verdict,
                    })

            return {
                "pit_universe": pit_mat,
                "instrument_identity_audit": inst_aud,
                "intraday_15m_summary": {k: v for k, v in intraday_mat.items() if k != "rows"},
                "intraday_15m_top_rows": (intraday_mat.get("rows") or [])[:30],
                "orb_vwap_parity": orb_parity,
                "corporate_action_audit": ca_audit,
                "pit_backtest_comparison": {
                    "before_experiment_id": non_pit_exp.experiment_id if non_pit_exp else None,
                    "after_experiment_id": pit_exp.experiment_id if pit_exp else None,
                    "before_data_depth": (json.loads(non_pit_exp.summary_json or "{}").get("data_depth_audit") if non_pit_exp else None),
                    "after_data_depth": (json.loads(pit_exp.summary_json or "{}").get("data_depth_audit") if pit_exp else None),
                    "rows": pit_comparison,
                },
            }

    return _cached_json(
        request,
        response,
        key="quant_lab:track_d_integrity",
        tags=["quant_lab", "track_d"],
        ttl_seconds=300,
        builder=_build,
    )


@router.get("/track-e-swing")
def get_quant_lab_track_e_swing(request: Request, response: Response) -> Any:
    """Serve Track E Multi-Day (1-5 Session) Swing Execution, Portfolio Validation,
    Walk-Forward Multiple-Testing Results, Effective-Dated Cost Audit & Track D 8-Point Reconciliation."""
    docs_dir = Path(__file__).resolve().parents[3] / "docs" / "nse_swing"

    def _load_json(fname: str) -> dict[str, Any]:
        p = docs_dir / fname
        if not p.exists():
            return {}
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _build() -> dict[str, Any]:
        cov_audit = _load_json("TRACK_E_DATA_COVERAGE_AUDIT.json")
        cost_audit = _load_json("TRACK_E_EXECUTION_COST_AUDIT.json")
        port_report = _load_json("TRACK_E_PORTFOLIO_PARITY_REPORT.json")
        wf_report = _load_json("TRACK_E_WALK_FORWARD_RESULTS.json")

        with SessionLocal() as s:
            exp_count = int(s.scalar(select(func.count(TrackESwingExperiment.experiment_id))) or 0)
            trade_count = int(s.scalar(select(func.count(TrackESwingTrade.trade_id))) or 0)
            eq_count = int(s.scalar(select(func.count(TrackEPortfolioEquityPoint.point_id))) or 0)
            latest_batch = s.scalar(
                select(TrackESwingExperiment.batch_run_id)
                .order_by(desc(TrackESwingExperiment.created_at))
                .limit(1)
            )
        return {
            "execution_mode": "SWING_1_TO_5_SESSION",
            "db_persistence": {
                "experiments_persisted": exp_count,
                "trades_persisted": trade_count,
                "equity_points_persisted": eq_count,
                "latest_batch_run_id": latest_batch,
            },
            "data_coverage_audit": cov_audit,
            "execution_cost_audit": cost_audit,
            "portfolio_report": port_report,
            "walk_forward_results": wf_report,
        }

    return _cached_json(
        request,
        response,
        key="quant_lab:track_e_swing",
        tags=["quant_lab", "track_e"],
        ttl_seconds=300,
        builder=_build,
    )
