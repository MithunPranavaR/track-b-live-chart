"""Read-Only FastAPI Router for Phase 2 Market Intelligence & Stock Feature Engine (Section 19).

Endpoints:
- GET  /api/market-features/latest
- GET  /api/market-features/{session_date}
- GET  /api/market-breadth/latest
- GET  /api/market-regime/latest
- GET  /api/index-features/{index_code}/latest
- GET  /api/index-features/{index_code}?from=YYYY-MM-DD&to=YYYY-MM-DD
- GET  /api/stocks/{security_id}/features/latest
- GET  /api/stocks/{security_id}/features?from=YYYY-MM-DD&to=YYYY-MM-DD
- GET  /api/stocks/{security_id}/levels/latest
- GET  /api/stocks/{security_id}/intraday-features/latest
- GET  /api/feature-runs/latest
- GET  /api/feature-runs/{run_id}
- GET  /api/feature-runs/{run_id}/coverage
- GET  /api/feature-registry
- POST /api/feature-runs/{session_date}/replay  (admin-protected, async background execution)

NEVER runs full-universe calculations synchronously inside HTTP requests.
"""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, or_, select

from app import config
from app.market_features.config import load_phase2_config
from app.market_features.models import (
    FeatureCalculationRun,
    FeatureDefinitionRegistry,
    FeatureQualityLedger,
    IndexDailyFeatureSnapshot,
    MarketBreadthSnapshot,
    MarketRegimeSnapshot,
    StockDailyFeatureSnapshot,
    StockIntradayFeatureSnapshot,
    SupportResistanceReferenceLevel,
)
from app.market_features.service import MarketFeatureEngineService
from app.storage.database import SessionLocal

router = APIRouter()


def _f(val: Decimal | float | None) -> float | None:
    return float(val) if val is not None else None


def _check_admin(x_admin_token: str | None) -> None:
    expected = config.INGESTION_ADMIN_TOKEN
    if expected and (x_admin_token or "").strip() != expected:
        raise HTTPException(status_code=403, detail="Admin token required for feature replay operations.")


def _serialize_stock_snapshot(
    s: StockDailyFeatureSnapshot,
    levels: list[SupportResistanceReferenceLevel] | None = None,
) -> dict[str, Any]:
    st_map = json.loads(s.feature_status_map_json or "{}")
    bk_det = json.loads(s.breakout_details_json or "{}")
    ps_det = json.loads(s.price_structure_json or "{}")
    deliv_det = json.loads(s.delivery_details_json or "{}")
    raw_rets = json.loads(s.raw_returns_json or "{}")
    bench_rets = json.loads(s.benchmark_returns_json or "{}")

    def _fv(val: Decimal | float | None, key: str) -> dict[str, Any]:
        return {
            "value": _f(val),
            "status": st_map.get(key, "AVAILABLE" if val is not None else "INSUFFICIENT_HISTORY"),
        }

    return {
        "snapshot_id": s.id,
        "security": {
            "security_id": s.security_id,
            "security_key": s.security_key,
            "symbol": s.symbol,
            "exchange": s.exchange,
            "series": s.series,
            "isin": s.isin,
            "industry": s.industry,
            "index_memberships": json.loads(s.index_memberships_json or "[]"),
        },
        "as_of_session": s.session_date.isoformat(),
        "calculated_at": s.created_at.isoformat(),
        "feature_set_version": s.feature_set_version,
        "data_revision": s.data_revision,
        "calculation_run_id": s.calculation_run_id,
        "data_status": s.overall_status,
        "price_basis": s.price_basis,
        "adjustment_factor_version": s.adjustment_factor_version,
        "history_sessions": s.history_sessions,
        "price": {
            "raw_close": _f(s.raw_close),
            "adjusted_close": _f(s.adjusted_close),
            "open": _f(s.last_open),
            "high": _f(s.last_high),
            "low": _f(s.last_low),
            "volume": s.last_volume,
            "tick_size": _f(s.tick_size),
        },
        "returns": {
            "1d": _fv(s.return_1d, "return_1d"),
            "3d": _fv(s.return_3d, "return_3d"),
            "5d": _fv(s.return_5d, "return_5d"),
            "10d": _fv(s.return_10d, "return_10d"),
            "20d": _fv(s.return_20d, "return_20d"),
            "raw_returns": raw_rets,
        },
        "momentum": {
            "rsi_14": _fv(s.rsi_14, "rsi_14"),
            "macd_line": _fv(s.macd_line, "macd_line"),
            "macd_signal": _fv(s.macd_signal, "macd_signal"),
            "macd_histogram": _fv(s.macd_histogram, "macd_histogram"),
            "roc_5": _fv(s.roc_5, "roc_5"),
            "roc_10": _fv(s.roc_10, "roc_10"),
            "roc_20": _fv(s.roc_20, "roc_20"),
            "obv": {"value": s.obv, "status": st_map.get("obv", "AVAILABLE" if s.obv is not None else "INSUFFICIENT_HISTORY")},
            "obv_slope_5d": _f(s.obv_slope_5d),
            "obv_direction_5d": s.obv_direction_5d,
        },
        "relative_strength": {
            "nifty50_excess_1d": _fv(s.rs_excess_nifty_1d, "rs_excess_nifty_1d"),
            "nifty50_excess_3d": _fv(s.rs_excess_nifty_3d, "rs_excess_nifty_3d"),
            "nifty50_excess_5d": _fv(s.rs_excess_nifty_5d, "rs_excess_nifty_5d"),
            "nifty50_excess_10d": _fv(s.rs_excess_nifty_10d, "rs_excess_nifty_10d"),
            "nifty50_excess_20d": _fv(s.rs_excess_nifty_20d, "rs_excess_nifty_20d"),
            "rs_ratio_nifty": _fv(s.rs_ratio_nifty, "rs_ratio_nifty"),
            "rs_ratio_nifty_change_5d": _fv(s.rs_ratio_nifty_change_5d, "rs_ratio_nifty_change_5d"),
            "rs_ratio_nifty_slope_5d": _fv(s.rs_ratio_nifty_slope_5d, "rs_ratio_nifty_slope_5d"),
            "benchmark_type": s.benchmark_type,
            "benchmark_code": s.benchmark_code,
            "benchmark_is_proxy": s.benchmark_is_proxy,
            "benchmark_peer_count": s.benchmark_peer_count,
            "resolution_reason": s.benchmark_resolution_reason,
            "benchmark_return_5d": _f(s.benchmark_return_5d),
            "benchmark_returns": bench_rets,
            "benchmark_excess_5d": _fv(s.rs_excess_benchmark_5d, "rs_excess_benchmark_5d"),
            "rs_ratio_benchmark": _fv(s.rs_ratio_benchmark, "rs_ratio_benchmark"),
            "rs_ratio_benchmark_change_5d": _fv(s.rs_ratio_benchmark_change_5d, "rs_ratio_benchmark_change_5d"),
        },
        "trend": {
            "ema9": _f(s.ema_9),
            "ema20": _f(s.ema_20),
            "ema50": _f(s.ema_50),
            "sma200": _f(s.sma_200),
            "ema20_slope_1": _f(s.ema20_slope_1),
            "ema20_slope_3": _f(s.ema20_slope_3),
            "ema20_slope_5": _f(s.ema20_slope_5),
            "ema50_slope_5": _f(s.ema50_slope_5),
            "ema20_rising_5d": s.ema20_rising_5d,
            "close_above_ema9": s.close_above_ema9,
            "close_above_ema20": s.close_above_ema20,
            "close_above_ema50": s.close_above_ema50,
            "close_above_sma200": s.close_above_sma200,
            "ema9_above_ema20": s.ema9_above_ema20,
            "ema20_above_ema50": s.ema20_above_ema50,
            "ema50_above_sma200": s.ema50_above_sma200,
        },
        "breakout": {
            "type": s.breakout_type,
            "state": s.breakout_state,
            "reference_level": _f(s.breakout_reference_level),
            "distance_pct": _f(s.breakout_distance_pct),
            "prior_20d_high": _fv(s.prior_20d_high, "prior_20d_high"),
            "prior_50d_high": _fv(s.prior_50d_high, "prior_50d_high"),
            "prior_252d_high": _fv(s.prior_252d_high, "prior_252d_high"),
            "prior_20d_low": _f(s.prior_20d_low),
            "prior_50d_low": _f(s.prior_50d_low),
            "prior_252d_low": _f(s.prior_252d_low),
            "failed_breakout_active": s.failed_breakout_active,
            "volume_ratio_20d": _f(s.volume_ratio_20d_mean),
            **bk_det,
        },
        "volume": {
            "prior_20d_mean": _f(s.prior_20d_vol_mean),
            "prior_20d_median": _f(s.prior_20d_vol_median),
            "prior_60d_mean": _f(s.prior_60d_vol_mean),
            "ratio_20d_mean": _fv(s.volume_ratio_20d_mean, "volume_ratio_20d_mean"),
            "ratio_20d_median": _fv(s.volume_ratio_20d_median, "volume_ratio_20d_median"),
            "band": s.volume_band,
            "median_traded_value_20d_inr": _fv(s.median_traded_value_20d_inr, "median_traded_value_20d_inr"),
            "close_location": _fv(s.close_location, "close_location"),
        },
        "delivery": {
            "delivery_pct": _f(s.delivery_pct),
            "delivery_pct_calculated": _f(s.delivery_pct_calculated),
            "prior_20d_median_pct": _f(s.delivery_prior_20d_median_pct),
            "prior_60d_median_pct": _f(s.delivery_prior_60d_median_pct),
            "ratio_to_own_median": _fv(s.delivery_ratio_20d, "delivery_ratio_20d"),
            "delta_20d_pp": _f(s.delivery_delta_20d_pp),
            "qty_ratio_20d": _f(s.delivery_qty_ratio_20d),
            "status": s.delivery_state,
            **deliv_det,
        },
        "price_structure": {
            "state": s.price_structure_state,
            "higher_high": s.higher_high,
            "higher_low": s.higher_low,
            **ps_det,
        },
        "reference_levels": [
            {
                "level_type": lv.level_type,
                "adjusted_price": _f(lv.adjusted_price),
                "raw_price": _f(lv.raw_price),
                "source_window": lv.source_window,
                "reference_date": lv.reference_date.isoformat() if lv.reference_date else None,
                "known_from_session": lv.known_from_session.isoformat() if lv.known_from_session else None,
                "calculation_method": lv.calculation_method,
                "formula_version": lv.formula_version,
                "distance_inr": _f(lv.distance_inr),
                "distance_pct": _f(lv.distance_pct),
                "role": lv.role,
                "status": lv.status,
            }
            for lv in (levels or [])
        ],
        "coverage": s.feature_coverage_pct,
        "feature_coverage_pct": s.feature_coverage_pct,
        "field_statuses": st_map,
        "quality_warnings": json.loads(s.quality_warnings_json or "[]"),
    }


def _serialize_index_snapshot(ix: IndexDailyFeatureSnapshot) -> dict[str, Any]:
    st_map = json.loads(ix.feature_status_map_json or "{}")
    return {
        "snapshot_id": ix.id,
        "index_code": ix.index_code,
        "display_name": ix.display_name,
        "index_kind": ix.index_kind,
        "as_of_session": ix.session_date.isoformat(),
        "calculated_at": ix.created_at.isoformat(),
        "feature_set_version": ix.feature_set_version,
        "calculation_run_id": ix.calculation_run_id,
        "data_status": ix.overall_status,
        "price_basis": ix.price_basis,
        "history_sessions": ix.history_sessions,
        "close": _f(ix.close),
        "returns": {
            "1d": {"value": _f(ix.return_1d), "status": st_map.get("return_1d", "AVAILABLE")},
            "3d": {"value": _f(ix.return_3d), "status": st_map.get("return_3d", "AVAILABLE")},
            "5d": {"value": _f(ix.return_5d), "status": st_map.get("return_5d", "AVAILABLE")},
            "10d": {"value": _f(ix.return_10d), "status": st_map.get("return_10d", "AVAILABLE")},
            "20d": {"value": _f(ix.return_20d), "status": st_map.get("return_20d", "AVAILABLE")},
        },
        "trend": {
            "ema9": _f(ix.ema_9),
            "ema20": _f(ix.ema_20),
            "ema50": _f(ix.ema_50),
            "sma200": _f(ix.sma_200),
            "ema20_slope_1": _f(ix.ema20_slope_1),
            "ema20_slope_3": _f(ix.ema20_slope_3),
            "ema20_slope_5": _f(ix.ema20_slope_5),
            "ema20_rising_5d": ix.ema20_rising_5d,
            "close_above_ema20": ix.close_above_ema20,
            "close_above_ema50": ix.close_above_ema50,
            "close_above_sma200": ix.close_above_sma200,
            "ema20_above_ema50": ix.ema20_above_ema50,
            "reclaimed_ema20": ix.reclaimed_ema20,
        },
        "reference_levels": {
            "prior_20d_high": _f(ix.prior_20d_high),
            "prior_20d_low": _f(ix.prior_20d_low),
            "prior_50d_high": _f(ix.prior_50d_high),
            "prior_50d_low": _f(ix.prior_50d_low),
            "prior_252d_high": _f(ix.prior_252d_high),
            "prior_252d_low": _f(ix.prior_252d_low),
        },
        "rs_vs_nifty_5d": {"value": _f(ix.rs_vs_nifty_5d), "status": ix.rs_vs_nifty_status},
        "coverage": ix.feature_coverage_pct,
        "quality_warnings": json.loads(ix.quality_warnings_json or "[]"),
    }


def _serialize_breadth(b: MarketBreadthSnapshot) -> dict[str, Any]:
    return {
        "snapshot_id": b.id,
        "scope": b.scope,
        "index_code": b.index_code,
        "as_of_session": b.session_date.isoformat(),
        "calculated_at": b.created_at.isoformat(),
        "feature_set_version": b.feature_set_version,
        "calculation_run_id": b.calculation_run_id,
        "data_status": b.breadth_status,
        "coverage": {
            "expected": b.expected_constituent_count,
            "valid": b.valid_constituent_count,
            "excluded_or_missing": b.excluded_or_missing_count,
            "coverage_pct": b.coverage_pct,
        },
        "advances": b.advances,
        "declines": b.declines,
        "unchanged": b.unchanged,
        "advance_decline_ratio": _f(b.advance_decline_ratio),
        "ad_ratio_status": b.ad_ratio_status,
        "above_ema20_count": b.above_ema20_count,
        "pct_above_ema20": _f(b.pct_above_ema20),
        "above_rising_ema20_count": b.above_rising_ema20_count,
        "pct_above_rising_ema20": _f(b.pct_above_rising_ema20),
        "above_ema50_count": b.above_ema50_count,
        "pct_above_ema50": _f(b.pct_above_ema50),
        "new_20d_high_close_count": b.new_20d_high_close_count,
        "new_20d_low_close_count": b.new_20d_low_close_count,
        "new_52w_high_close_count": b.new_52w_high_close_count,
        "new_52w_low_close_count": b.new_52w_low_close_count,
        "new_52w_eligible_count": b.new_52w_eligible_count,
        "equal_weight_return_1d": _f(b.equal_weight_return_1d),
        "equal_weight_return_3d": _f(b.equal_weight_return_3d),
        "equal_weight_return_5d": _f(b.equal_weight_return_5d),
        "breadth_change_1d_pp": _f(b.breadth_change_1d_pp),
        "breadth_change_3d_pp": _f(b.breadth_change_3d_pp),
        "breadth_change_5d_pp": _f(b.breadth_change_5d_pp),
    }


def _build_market_payload(session: Any, session_date: date) -> dict[str, Any]:
    regime = session.scalar(
        select(MarketRegimeSnapshot)
        .where(MarketRegimeSnapshot.session_date == session_date, MarketRegimeSnapshot.is_active.is_(True))
        .order_by(desc(MarketRegimeSnapshot.data_revision))
        .limit(1)
    )
    if regime is None:
        raise HTTPException(status_code=404, detail=f"No Phase 2 market feature snapshot found for {session_date.isoformat()}.")
    breadth_rows = session.scalars(
        select(MarketBreadthSnapshot).where(MarketBreadthSnapshot.calculation_run_id == regime.calculation_run_id)
    ).all()
    idx_rows = session.scalars(
        select(IndexDailyFeatureSnapshot).where(IndexDailyFeatureSnapshot.calculation_run_id == regime.calculation_run_id)
    ).all()
    overall_b = next((b for b in breadth_rows if b.scope == "SELECTED_UNIVERSE"), None)
    return {
        "as_of_session": regime.session_date.isoformat(),
        "calculated_at": regime.classified_at.isoformat(),
        "feature_set_version": regime.feature_set_version,
        "calculation_run_id": regime.calculation_run_id,
        "data_status": "COMPLETE" if regime.regime != "DATA_INCOMPLETE" else "DATA_INCOMPLETE",
        "coverage": overall_b.coverage_pct if overall_b else 0.0,
        "market_regime": {
            "regime": regime.regime,
            "evidence_text": regime.evidence_text,
            "boolean_tests": json.loads(regime.boolean_tests_json or "{}"),
            "input_values": json.loads(regime.input_values_json or "{}"),
            "missing_inputs": json.loads(regime.missing_inputs_json or "[]"),
        },
        "breadth": {
            "selected_universe": _serialize_breadth(overall_b) if overall_b else None,
            "by_index": [_serialize_breadth(b) for b in breadth_rows if b.scope == "INDEX_MEMBERSHIP"],
        },
        "indices": [_serialize_index_snapshot(ix) for ix in idx_rows],
        "insight": json.loads(regime.market_insight_json or "{}"),
    }


# =============================================================================
# Market-Level Read Endpoints (Section 19.1)
# =============================================================================


@router.get("/market-features/latest")
def api_market_features_latest() -> dict[str, Any]:
    with SessionLocal() as s:
        latest = s.scalar(
            select(MarketRegimeSnapshot)
            .where(MarketRegimeSnapshot.is_active.is_(True))
            .order_by(desc(MarketRegimeSnapshot.session_date), desc(MarketRegimeSnapshot.data_revision))
            .limit(1)
        )
        if latest is None:
            raise HTTPException(status_code=404, detail="No Phase 2 market feature snapshots available yet.")
        return _build_market_payload(s, latest.session_date)


@router.get("/market-features/{session_date}")
def api_market_features_by_date(session_date: date) -> dict[str, Any]:
    with SessionLocal() as s:
        return _build_market_payload(s, session_date)


@router.get("/market-breadth/latest")
def api_market_breadth_latest() -> dict[str, Any]:
    with SessionLocal() as s:
        latest = s.scalar(
            select(MarketBreadthSnapshot)
            .where(MarketBreadthSnapshot.scope == "SELECTED_UNIVERSE", MarketBreadthSnapshot.is_active.is_(True))
            .order_by(desc(MarketBreadthSnapshot.session_date), desc(MarketBreadthSnapshot.data_revision))
            .limit(1)
        )
        if latest is None:
            raise HTTPException(status_code=404, detail="No market breadth snapshot available.")
        by_idx = s.scalars(
            select(MarketBreadthSnapshot).where(
                MarketBreadthSnapshot.calculation_run_id == latest.calculation_run_id,
                MarketBreadthSnapshot.scope == "INDEX_MEMBERSHIP",
            )
        ).all()
        return {
            "as_of_session": latest.session_date.isoformat(),
            "calculated_at": latest.created_at.isoformat(),
            "feature_set_version": latest.feature_set_version,
            "calculation_run_id": latest.calculation_run_id,
            "data_status": latest.breadth_status,
            "coverage": latest.coverage_pct,
            "selected_universe": _serialize_breadth(latest),
            "by_index": [_serialize_breadth(b) for b in by_idx],
        }


@router.get("/market-regime/latest")
def api_market_regime_latest() -> dict[str, Any]:
    with SessionLocal() as s:
        latest = s.scalar(
            select(MarketRegimeSnapshot)
            .where(MarketRegimeSnapshot.is_active.is_(True))
            .order_by(desc(MarketRegimeSnapshot.session_date), desc(MarketRegimeSnapshot.data_revision))
            .limit(1)
        )
        if latest is None:
            raise HTTPException(status_code=404, detail="No market regime snapshot available.")
        return {
            "as_of_session": latest.session_date.isoformat(),
            "calculated_at": latest.classified_at.isoformat(),
            "feature_set_version": latest.feature_set_version,
            "calculation_run_id": latest.calculation_run_id,
            "data_status": "COMPLETE" if latest.regime != "DATA_INCOMPLETE" else "DATA_INCOMPLETE",
            "coverage": (json.loads(latest.input_values_json or "{}")).get("universe_coverage_pct"),
            "regime": latest.regime,
            "evidence_text": latest.evidence_text,
            "boolean_tests": json.loads(latest.boolean_tests_json or "{}"),
            "input_values": json.loads(latest.input_values_json or "{}"),
            "missing_inputs": json.loads(latest.missing_inputs_json or "[]"),
        }


@router.get("/index-features/{index_code}/latest")
def api_index_features_latest(index_code: str) -> dict[str, Any]:
    code = index_code.strip().upper()
    with SessionLocal() as s:
        ix = s.scalar(
            select(IndexDailyFeatureSnapshot)
            .where(IndexDailyFeatureSnapshot.index_code == code, IndexDailyFeatureSnapshot.is_active.is_(True))
            .order_by(desc(IndexDailyFeatureSnapshot.session_date), desc(IndexDailyFeatureSnapshot.data_revision))
            .limit(1)
        )
        if ix is None:
            raise HTTPException(status_code=404, detail=f"No index feature snapshot for {code}.")
        return _serialize_index_snapshot(ix)


@router.get("/index-features/{index_code}")
def api_index_features_range(
    index_code: str,
    from_date: date | None = Query(default=None, alias="from"),
    to_date: date | None = Query(default=None, alias="to"),
    limit: int = Query(default=200, ge=1, le=500),
) -> dict[str, Any]:
    code = index_code.strip().upper()
    with SessionLocal() as s:
        q = select(IndexDailyFeatureSnapshot).where(
            IndexDailyFeatureSnapshot.index_code == code,
            IndexDailyFeatureSnapshot.is_active.is_(True),
        )
        if from_date:
            q = q.where(IndexDailyFeatureSnapshot.session_date >= from_date)
        if to_date:
            q = q.where(IndexDailyFeatureSnapshot.session_date <= to_date)
        rows = s.scalars(q.order_by(IndexDailyFeatureSnapshot.session_date.asc()).limit(limit)).all()
        return {
            "index_code": code,
            "count": len(rows),
            "items": [_serialize_index_snapshot(r) for r in rows],
        }


# =============================================================================
# Stock-Level Read Endpoints (Section 19.2)
# =============================================================================


def _find_latest_stock_snapshot(session: Any, security_id: str) -> StockDailyFeatureSnapshot | None:
    ident = security_id.strip()
    ident_u = ident.upper()
    return session.scalar(
        select(StockDailyFeatureSnapshot)
        .where(
            StockDailyFeatureSnapshot.is_active.is_(True),
            or_(
                StockDailyFeatureSnapshot.security_id == ident,
                StockDailyFeatureSnapshot.security_key == ident,
                StockDailyFeatureSnapshot.symbol == ident_u,
            ),
        )
        .order_by(desc(StockDailyFeatureSnapshot.session_date), desc(StockDailyFeatureSnapshot.data_revision))
        .limit(1)
    )


@router.get("/stocks/{security_id}/features/latest")
def api_stock_features_latest(security_id: str) -> dict[str, Any]:
    with SessionLocal() as s:
        snap = _find_latest_stock_snapshot(s, security_id)
        if snap is None:
            raise HTTPException(status_code=404, detail=f"No Phase 2 stock feature snapshot found for {security_id}.")
        levels = s.scalars(
            select(SupportResistanceReferenceLevel).where(
                SupportResistanceReferenceLevel.calculation_run_id == snap.calculation_run_id,
                SupportResistanceReferenceLevel.security_key == snap.security_key,
            )
        ).all()
        return _serialize_stock_snapshot(snap, levels=levels)


@router.get("/stocks/{security_id}/features")
def api_stock_features_range(
    security_id: str,
    from_date: date | None = Query(default=None, alias="from"),
    to_date: date | None = Query(default=None, alias="to"),
    limit: int = Query(default=200, ge=1, le=500),
) -> dict[str, Any]:
    ident = security_id.strip()
    ident_u = ident.upper()
    with SessionLocal() as s:
        q = select(StockDailyFeatureSnapshot).where(
            StockDailyFeatureSnapshot.is_active.is_(True),
            or_(
                StockDailyFeatureSnapshot.security_id == ident,
                StockDailyFeatureSnapshot.security_key == ident,
                StockDailyFeatureSnapshot.symbol == ident_u,
            ),
        )
        if from_date:
            q = q.where(StockDailyFeatureSnapshot.session_date >= from_date)
        if to_date:
            q = q.where(StockDailyFeatureSnapshot.session_date <= to_date)
        rows = s.scalars(q.order_by(StockDailyFeatureSnapshot.session_date.asc()).limit(limit)).all()
        return {
            "security_id": security_id,
            "count": len(rows),
            "items": [_serialize_stock_snapshot(r) for r in rows],
        }


@router.get("/stocks/{security_id}/levels/latest")
def api_stock_levels_latest(security_id: str) -> dict[str, Any]:
    with SessionLocal() as s:
        snap = _find_latest_stock_snapshot(s, security_id)
        if snap is None:
            raise HTTPException(status_code=404, detail=f"No feature snapshot found for {security_id}.")
        levels = s.scalars(
            select(SupportResistanceReferenceLevel)
            .where(
                SupportResistanceReferenceLevel.calculation_run_id == snap.calculation_run_id,
                SupportResistanceReferenceLevel.security_key == snap.security_key,
            )
            .order_by(desc(SupportResistanceReferenceLevel.adjusted_price))
        ).all()
        return {
            "security": {"security_id": snap.security_id, "symbol": snap.symbol},
            "as_of_session": snap.session_date.isoformat(),
            "calculated_at": snap.created_at.isoformat(),
            "feature_set_version": snap.feature_set_version,
            "calculation_run_id": snap.calculation_run_id,
            "data_status": snap.overall_status,
            "coverage": snap.feature_coverage_pct,
            "price_basis": snap.price_basis,
            "context_disclaimer": "Approximate reference levels for chart context only; never guaranteed support/resistance or standalone signals.",
            "levels": [
                {
                    "level_type": lv.level_type,
                    "adjusted_price": _f(lv.adjusted_price),
                    "raw_price": _f(lv.raw_price),
                    "source_window": lv.source_window,
                    "reference_date": lv.reference_date.isoformat() if lv.reference_date else None,
                    "known_from_session": lv.known_from_session.isoformat() if lv.known_from_session else None,
                    "calculation_method": lv.calculation_method,
                    "formula_version": lv.formula_version,
                    "distance_inr": _f(lv.distance_inr),
                    "distance_pct": _f(lv.distance_pct),
                    "role": lv.role,
                    "status": lv.status,
                }
                for lv in levels
            ],
        }


@router.get("/stocks/{security_id}/intraday-features/latest")
def api_stock_intraday_latest(security_id: str) -> dict[str, Any]:
    ident = security_id.strip()
    ident_u = ident.upper()
    with SessionLocal() as s:
        row = s.scalar(
            select(StockIntradayFeatureSnapshot)
            .where(
                or_(
                    StockIntradayFeatureSnapshot.security_id == ident,
                    StockIntradayFeatureSnapshot.security_key == ident,
                    StockIntradayFeatureSnapshot.symbol == ident_u,
                )
            )
            .order_by(desc(StockIntradayFeatureSnapshot.session_date), desc(StockIntradayFeatureSnapshot.snapshot_timestamp))
            .limit(1)
        )
        if row is None:
            raise HTTPException(status_code=404, detail=f"No intraday observation snapshot found for {security_id}.")
        return {
            "security": {"security_id": row.security_id, "symbol": row.symbol},
            "as_of_session": row.session_date.isoformat(),
            "snapshot_timestamp": row.snapshot_timestamp.isoformat(),
            "calculated_at": row.created_at.isoformat(),
            "feature_set_version": row.feature_set_version,
            "calculation_run_id": row.calculation_run_id,
            "data_status": row.data_status,
            "coverage": 100.0 if row.data_status == "AVAILABLE" else 0.0,
            "interval": row.interval,
            "vwap": {
                "value": _f(row.vwap_value),
                "method": row.vwap_method,
                "last_bar_close": _f(row.last_bar_close),
                "close_above_vwap": row.close_above_vwap,
                "distance_from_vwap_pct": _f(row.distance_from_vwap_pct),
            },
            "opening_range": {
                "status": row.orb_status,
                "high": _f(row.orb_high),
                "low": _f(row.orb_low),
                "midpoint": _f(row.orb_midpoint),
                "close_above_orb_high": row.close_above_orb_high,
            },
            "same_time_volume": {
                "bucket": row.tod_bucket,
                "bucket_volume": row.tod_bucket_volume,
                "baseline_mean_volume": _f(row.tod_baseline_mean_volume),
                "baseline_sessions": row.tod_baseline_sessions,
                "intraday_rvol_bucket": _f(row.intraday_rvol_bucket),
            },
            "quality_notes": json.loads(row.quality_notes_json or "[]"),
            "observation_only_disclaimer": "Observational Phase 2 intraday feature only; never an entry or buy signal.",
        }


# =============================================================================
# Operations & Feature Registry Endpoints (Section 19.3)
# =============================================================================


@router.get("/feature-registry")
def api_feature_registry() -> dict[str, Any]:
    cfg = load_phase2_config()
    with SessionLocal() as s:
        rows = s.scalars(select(FeatureDefinitionRegistry).order_by(FeatureDefinitionRegistry.category.asc(), FeatureDefinitionRegistry.feature_id.asc())).all()
    return {
        "feature_set_version": cfg.version,
        "config_hash": cfg.config_hash,
        "count": len(rows),
        "items": [
            {
                "feature_id": r.feature_id,
                "display_name": r.display_name,
                "category": r.category,
                "description": r.description,
                "unit": r.unit,
                "value_type": r.value_type,
                "lookback_period": r.lookback_period,
                "formula": r.formula,
                "formula_version": r.formula_version,
                "warmup_rule": r.warmup_rule,
                "applicability": r.applicability,
                "is_intraday": r.is_intraday,
                "downstream_usage": r.downstream_usage,
                "missing_data_semantics": r.missing_data_semantics,
            }
            for r in rows
        ],
    }


@router.get("/feature-runs/latest")
def api_feature_runs_latest() -> dict[str, Any]:
    with SessionLocal() as s:
        latest = s.scalar(select(FeatureCalculationRun).order_by(desc(FeatureCalculationRun.created_at)).limit(1))
        if latest is None:
            raise HTTPException(status_code=404, detail="No Phase 2 feature calculation runs found.")
        svc = MarketFeatureEngineService(session_factory=SessionLocal)
        return svc.get_run_report(latest.id)


@router.get("/feature-runs/{run_id}")
def api_feature_run_detail(run_id: str) -> dict[str, Any]:
    svc = MarketFeatureEngineService(session_factory=SessionLocal)
    try:
        return svc.get_run_report(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/feature-runs/{run_id}/coverage")
def api_feature_run_coverage(
    run_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    svc = MarketFeatureEngineService(session_factory=SessionLocal)
    try:
        rep = svc.get_run_report(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    with SessionLocal() as s:
        ledger_rows = s.scalars(
            select(FeatureQualityLedger)
            .where(FeatureQualityLedger.calculation_run_id == run_id)
            .order_by(FeatureQualityLedger.symbol.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    return {
        "calculation_run_id": run_id,
        "as_of_session": rep["as_of_session"],
        "feature_set_version": rep["feature_set_version"],
        "data_status": rep["status"],
        "coverage": rep["coverage"],
        "alerts": rep["alerts"],
        "quality_ledger_page": [
            {
                "symbol": r.symbol,
                "security_id": r.security_id,
                "feature_group": r.feature_group,
                "status": r.status,
                "required_input_count": r.required_input_count,
                "available_input_count": r.available_input_count,
                "missing_fields": json.loads(r.missing_fields_json or "[]"),
                "warmup_limitation": r.warmup_limitation,
                "action_adjustment_warning": r.action_adjustment_warning,
                "calculation_error": r.calculation_error,
            }
            for r in ledger_rows
        ],
    }


class FeatureReplayIn(BaseModel):
    replay_reason: str = Field(default="ADMIN_MANUAL_REPLAY", max_length=200)


@router.post("/feature-runs/{session_date}/replay")
def api_feature_run_replay(
    session_date: date,
    payload: FeatureReplayIn | None = None,
    x_admin_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _check_admin(x_admin_token)
    svc = MarketFeatureEngineService(session_factory=SessionLocal)
    reason = payload.replay_reason if payload else "ADMIN_MANUAL_REPLAY"
    return svc.submit_background_replay(session_date, replay_reason=reason)
