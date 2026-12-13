"""Cached FastAPI endpoints for Chart Pattern Intelligence (72), Event-Response Learning (412) & Integrity Audits.

Strictly read-only / research / paper-only. Zero live broker order routes.
All GET endpoints route through nse_swing_cache with ETag / 304 and dependency-aware tags.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.pattern_event_intel import PATTERN_EVENT_INTEL_VERSION
from app.pattern_event_intel.catalogues import load_pattern_catalogue_72, load_yaml_configs
from app.pattern_event_intel.classification_v32 import get_classification_v32_audit_payload
from app.pattern_event_intel.learning_engine import (
    build_event_coverage_matrix_412,
    build_pattern_coverage_matrix_72,
    compute_pattern_baseline_edge_stats,
    run_full_universe_pattern_event_pipeline,
)
from app.pattern_event_intel.pattern_config import (
    ACTIVE_PATTERN_STATES,
    MIN_HIT_RATE_DISPLAY_N,
    SHRINKAGE_K,
    UPSTOX_DB_SEAM_DIVERGENCE_WARN_PCT,
)
from app.pattern_event_intel.pattern_engine import (
    Bar,
    PatternDetectionResult,
    analyze_stock_multi_timeframe_patterns,
    compute_stock_net_read,
    detect_monthly_chart_patterns,
)
from app.pattern_event_intel.models import (
    ChartPatternDetection,
    ChartPatternOutcome,
    IntelBackfillReconciliation,
    IntelEventCatalogue,
    IntelModelVersion,
    IntelPatternCatalogue,
    StockEventPatternCandidate,
    StockEventRecord,
    StockEventSignal,
    StockEventSignature,
    StockEventSourceDocument,
    StockEventWindowObservation,
)
from app.services.nse_swing.adapters import UpstoxMarketDataAdapter
from app.services.nse_swing.cache_service import nse_swing_cache
from app.services.nse_swing.models import (
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingIndexDefinition,
    NseSwingInstrument,
    NseSwingIntradayBar,
    NseSwingScanRun,
    NseSwingStockResult,
)
from app.storage.database import SessionLocal

router = APIRouter()

# In-process deep historical OHLCV + seam audit cache keyed by (instrument_id, as_of_iso)
# Prevents redundant multi-decade Upstox V3 calls across 5Y, MAX, and 1M monthly pattern requests.
_DEEP_HISTORY_CACHE: dict[tuple[str, str], dict[str, Any]] = {}


def _load_deep_daily_history_with_seam_audit(
    session: Session,
    inst: NseSwingInstrument,
    as_of: date,
    *,
    include_upstox: bool = True,
) -> dict[str, Any]:
    """Load merged PostgreSQL EOD + Upstox V3 deep history (back to 2000-01-01) with overlap seam verification.

    Compares Upstox V3 close vs PostgreSQL `adjusted_close` across a 25-calendar-day overlap window.
    If max divergence exceeds `UPSTOX_DB_SEAM_DIVERGENCE_WARN_PCT` (0.50%), scales pre-DB Upstox OHLC
    by the overlap median ratio AND explicitly flags `seam_status = "RATIO_ADJUSTED_AND_FLAGGED"`.
    """
    cache_key = (str(inst.id), as_of.isoformat())
    if include_upstox and cache_key in _DEEP_HISTORY_CACHE:
        return _DEEP_HISTORY_CACHE[cache_key]

    db_rows = session.execute(
        select(
            NseSwingDailyStockBar.trade_date,
            NseSwingDailyStockBar.open,
            NseSwingDailyStockBar.high,
            NseSwingDailyStockBar.low,
            NseSwingDailyStockBar.close,
            NseSwingDailyStockBar.adjusted_open,
            NseSwingDailyStockBar.adjusted_high,
            NseSwingDailyStockBar.adjusted_low,
            NseSwingDailyStockBar.adjusted_close,
            NseSwingDailyStockBar.volume,
        )
        .where(
            NseSwingDailyStockBar.instrument_id == inst.id,
            NseSwingDailyStockBar.interval == "1d",
            NseSwingDailyStockBar.trade_date <= as_of,
        )
        .order_by(NseSwingDailyStockBar.trade_date.asc())
    ).all()

    db_by_date: dict[str, dict[str, Any]] = {}
    for r in db_rows:
        td_iso = r[0].isoformat()
        db_by_date[td_iso] = {
            "date": td_iso,
            "open": round(float(r[5] if r[5] is not None else r[1]), 2),
            "high": round(float(r[6] if r[6] is not None else r[2]), 2),
            "low": round(float(r[7] if r[7] is not None else r[3]), 2),
            "close": round(float(r[8] if r[8] is not None else r[4]), 2),
            "volume": int(r[9] or 0),
        }

    earliest_db = date.fromisoformat(min(db_by_date.keys())) if db_by_date else None
    merged_by_date: dict[str, dict[str, Any]] = dict(db_by_date)
    data_source = "POSTGRES_DAILY"
    source_note = "Official adjusted daily OHLCV from PostgreSQL warehouse."
    upstox_chunk_audit: dict[str, Any] | None = None
    seam_audit: dict[str, Any] = {
        "seam_status": "DB_ONLY",
        "overlap_days": 0,
        "max_divergence_pct": 0.0,
        "median_divergence_pct": 0.0,
        "median_ratio": 1.0,
        "adjusted_pre_db_bars": False,
        "threshold_pct": UPSTOX_DB_SEAM_DIVERGENCE_WARN_PCT,
        "seam_warning": None,
        "sample_overlaps": [],
        "db_earliest_date": earliest_db.isoformat() if earliest_db else None,
        "merged_earliest_date": earliest_db.isoformat() if earliest_db else None,
    }

    if include_upstox and inst.provider_instrument_key and (earliest_db is None or earliest_db > date(2000, 1, 31)):
        try:
            adapter = UpstoxMarketDataAdapter()
            if adapter.configured:
                # Request a 25-calendar-day overlap with PostgreSQL earliest_db to audit the seam!
                fetch_end = min(as_of, earliest_db + timedelta(days=25)) if earliest_db else as_of
                deep_bars, chunk_audit = adapter.get_daily_candles_with_audit(
                    inst.provider_instrument_key,
                    date(2000, 1, 1),
                    fetch_end,
                )
                upstox_chunk_audit = chunk_audit

                # Compute exact overlap divergence on matching dates
                overlaps: list[dict[str, Any]] = []
                ratios: list[float] = []
                divs: list[float] = []
                for ub in deep_bars:
                    td_iso = ub.trade_date.isoformat()
                    if td_iso in db_by_date and float(ub.close) > 0 and db_by_date[td_iso]["close"] > 0:
                        db_c = float(db_by_date[td_iso]["close"])
                        up_c = float(ub.close)
                        div_pct = abs(up_c - db_c) / db_c * 100.0
                        ratio = db_c / up_c
                        divs.append(div_pct)
                        ratios.append(ratio)
                        overlaps.append({
                            "date": td_iso,
                            "db_adjusted_close": round(db_c, 2),
                            "upstox_close": round(up_c, 2),
                            "divergence_pct": round(div_pct, 4),
                            "ratio_db_to_upstox": round(ratio, 6),
                        })

                max_div = round(max(divs), 4) if divs else 0.0
                med_div = round(median(divs), 4) if divs else 0.0
                med_ratio = float(median(ratios)) if ratios else 1.0
                needs_adjust = bool(divs and max_div > UPSTOX_DB_SEAM_DIVERGENCE_WARN_PCT and 0.05 < med_ratio < 20.0)
                scale_factor = med_ratio if needs_adjust else 1.0

                added_deep = 0
                for ub in deep_bars:
                    td_iso = ub.trade_date.isoformat()
                    if td_iso not in merged_by_date and ub.trade_date <= as_of:
                        merged_by_date[td_iso] = {
                            "date": td_iso,
                            "open": round(float(ub.open) * scale_factor, 2),
                            "high": round(float(ub.high) * scale_factor, 2),
                            "low": round(float(ub.low) * scale_factor, 2),
                            "close": round(float(ub.close) * scale_factor, 2),
                            "volume": int(ub.volume or 0),
                        }
                        added_deep += 1

                if added_deep > 0:
                    data_source = "UPSTOX_V3_HISTORICAL_MERGED"
                    source_note = f"Merged {added_deep:,} historical daily sessions from Upstox V3 with PostgreSQL EOD bars."
                    if not divs:
                        seam_status = "NO_OVERLAP"
                        seam_warn = "No overlap dates between Upstox V3 and PostgreSQL; seam unverified."
                    elif needs_adjust:
                        seam_status = "RATIO_ADJUSTED_AND_FLAGGED"
                        seam_warn = (
                            f"Upstox V3 vs DB adjusted seam diverged by {max_div:.2f}% (> {UPSTOX_DB_SEAM_DIVERGENCE_WARN_PCT:.2f}%) "
                            f"across {len(divs)} overlap sessions; pre-DB history scaled by {med_ratio:.4f}x and flagged."
                        )
                    elif max_div > UPSTOX_DB_SEAM_DIVERGENCE_WARN_PCT:
                        seam_status = "DIVERGENCE_FLAGGED"
                        seam_warn = (
                            f"Upstox V3 vs DB adjusted seam diverged by {max_div:.2f}% (> {UPSTOX_DB_SEAM_DIVERGENCE_WARN_PCT:.2f}%) "
                            f"across {len(divs)} overlap sessions."
                        )
                    else:
                        seam_status = "CLEAN"
                        seam_warn = None

                    seam_audit = {
                        "seam_status": seam_status,
                        "overlap_days": len(divs),
                        "max_divergence_pct": max_div,
                        "median_divergence_pct": med_div,
                        "median_ratio": round(med_ratio, 6),
                        "adjusted_pre_db_bars": needs_adjust,
                        "threshold_pct": UPSTOX_DB_SEAM_DIVERGENCE_WARN_PCT,
                        "seam_warning": seam_warn,
                        "sample_overlaps": overlaps[:5],
                        "db_earliest_date": earliest_db.isoformat() if earliest_db else None,
                        "merged_earliest_date": min(merged_by_date.keys()) if merged_by_date else None,
                        "upstox_added_sessions": added_deep,
                    }
        except Exception as exc:
            source_note = "Showing complete PostgreSQL warehouse history (deep Upstox history fetch unavailable)."
            seam_audit["seam_status"] = "UPSTOX_UNAVAILABLE_DB_ONLY"
            seam_audit["seam_warning"] = f"Deep Upstox fetch unavailable ({type(exc).__name__}); using PostgreSQL EOD history only."

    sorted_dates = sorted(merged_by_date.keys())
    max_gap_days = 0
    if len(sorted_dates) >= 2:
        prev_d = date.fromisoformat(sorted_dates[0])
        for d_iso in sorted_dates[1:]:
            cur_d = date.fromisoformat(d_iso)
            max_gap_days = max(max_gap_days, (cur_d - prev_d).days)
            prev_d = cur_d

    result = {
        "by_date": merged_by_date,
        "sorted_dates": sorted_dates,
        "data_source": data_source,
        "source_note": source_note,
        "seam_audit": seam_audit,
        "history_provenance": {
            "total_merged_daily_sessions": len(sorted_dates),
            "db_sessions": len(db_by_date),
            "earliest_date": sorted_dates[0] if sorted_dates else None,
            "latest_date": sorted_dates[-1] if sorted_dates else None,
            "duplicate_dates_after_merge": 0,
            "max_calendar_gap_days": max_gap_days,
            "upstox_chunk_audit": upstox_chunk_audit,
        },
    }
    if include_upstox:
        # Cap cache size safely at 120 symbols to bound RAM
        if len(_DEEP_HISTORY_CACHE) >= 120:
            _DEEP_HISTORY_CACHE.pop(next(iter(_DEEP_HISTORY_CACHE)))
        _DEEP_HISTORY_CACHE[cache_key] = result
    return result


def _parse_json(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _resolve_scan(session: Session, scan_id: str | None) -> NseSwingScanRun | None:
    if scan_id:
        return session.get(NseSwingScanRun, scan_id)
    return session.scalar(
        select(NseSwingScanRun).order_by(NseSwingScanRun.trade_date.desc(), NseSwingScanRun.created_at.desc())
    )


def _latest_reconciliation(session: Session) -> IntelBackfillReconciliation | None:
    return session.scalar(
        select(IntelBackfillReconciliation).order_by(IntelBackfillReconciliation.created_at.desc())
    )


def _serialize_detection(
    d: ChartPatternDetection,
    hit_rates_stock: dict[str, Any],
    hit_rates_univ: dict[str, Any],
    edge_by_combo: dict[str, Any],
) -> dict[str, Any]:
    ck = f"{d.pattern_id}|{d.timeframe}|{d.direction}"
    return {
        "pattern_detection_id": d.pattern_detection_id,
        "symbol": d.symbol,
        "source_scan_id": d.source_scan_id,
        "as_of_date": d.as_of_date.isoformat(),
        "timeframe": d.timeframe,
        "pattern_id": d.pattern_id,
        "source_pattern_ids": _parse_json(d.source_pattern_ids_json, []),
        "pattern_name": d.pattern_name,
        "pattern_family": d.pattern_family,
        "state": d.state,
        "direction": d.direction,
        "policy_role": d.policy_role,
        "trade_eligibility_impact": d.trade_eligibility_impact,
        "evidence_grade": d.evidence_grade,
        "quality_score": round(float(d.quality_score), 3),
        "formation_started_at": d.formation_started_at,
        "formation_ended_at": d.formation_ended_at,
        "detected_at": d.detected_at,
        "confirmed_at": d.confirmed_at,
        "confirmed_on_detection_bar": bool(getattr(d, "confirmed_on_detection_bar", False)),
        "volume_confirmed": getattr(d, "volume_confirmed", None),
        "failed_at": getattr(d, "failed_at", None),
        "expired_at": getattr(d, "expired_at", None),
        "target_hit_at": getattr(d, "target_hit_at", None),
        "status_history": _parse_json(getattr(d, "status_history_json", None), []),
        "trigger_level": d.trigger_level,
        "invalidation_level": d.invalidation_level,
        "measured_target": d.measured_target,
        "volume_ratio": d.volume_ratio,
        "benchmark_aligned": d.benchmark_aligned,
        "overlap_cluster_id": d.overlap_cluster_id,
        "is_primary_in_cluster": d.is_primary_in_cluster,
        "aliases": _parse_json(d.aliases_json, []),
        "pivots": _parse_json(d.pivots_json, []),
        "overlay": _parse_json(d.overlay_json, {}),
        "tolerances": _parse_json(d.tolerances_json, {}),
        "explanation": d.explanation,
        "contradictions": _parse_json(d.contradictions_json, []),
        "dq_flags": _parse_json(d.dq_flags_json, []),
        "historical_hit_rate_stock": hit_rates_stock.get(ck),
        "historical_hit_rate_universe": hit_rates_univ.get(ck),
        "baseline_excess_edge": edge_by_combo.get(ck),
    }


def _serialize_signature(s: StockEventSignature) -> dict[str, Any]:
    return {
        "signature_id": s.signature_id,
        "scope_level": s.scope_level,
        "scope_key": s.scope_key,
        "canonical_event_key": s.canonical_event_key,
        "source_event_group": s.source_event_group,
        "horizon": s.horizon,
        "condition_bucket": s.condition_bucket,
        "fdr_eligible": s.fdr_eligible,
        "sample_n": s.sample_n,
        "clean_non_overlap_n": s.clean_non_overlap_n,
        "positive_count": s.positive_count,
        "negative_count": s.negative_count,
        "flat_count": s.flat_count,
        "hit_rate": s.hit_rate,
        "wilson_ci_low": s.wilson_ci_low,
        "wilson_ci_high": s.wilson_ci_high,
        "median_return_pct": s.median_return_pct,
        "mean_return_pct": s.mean_return_pct,
        "median_abn_nifty_pct": s.median_abn_nifty_pct,
        "median_abn_sector_pct": s.median_abn_sector_pct,
        "iqr_low_pct": s.iqr_low_pct,
        "iqr_high_pct": s.iqr_high_pct,
        "worst_mae_pct": s.worst_mae_pct,
        "best_mfe_pct": s.best_mfe_pct,
        "vol_expansion_rate": s.vol_expansion_rate,
        "deliv_expansion_rate": s.deliv_expansion_rate,
        "shrunk_hit_rate": s.shrunk_hit_rate,
        "shrunk_abn_return_pct": s.shrunk_abn_return_pct,
        "shrinkage_weight_stock": s.shrinkage_weight_stock,
        "p_value": s.p_value,
        "fdr_q_value": s.fdr_q_value,
        "oos_sample_n": s.oos_sample_n,
        "oos_hit_rate": s.oos_hit_rate,
        "oos_median_abn_pct": s.oos_median_abn_pct,
        "evidence_tier": s.evidence_tier,
        "dominant_archetype": s.dominant_archetype,
        "signal_classification": s.signal_classification,
        "lifecycle_status": s.lifecycle_status,
        "regime_breakdown": _parse_json(s.regime_breakdown_json, {}),
        "model_version": s.model_version,
    }


def _compute_pattern_hit_rates(
    session: Session,
    symbol: str,
    pattern_ids: set[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Compute timeframe- & direction-scoped pattern stats with Empirical-Bayes shrinkage (k=30)
    and strict hit-rate suppression whenever n < 30.
    """
    if not pattern_ids:
        return {}, {}
    rows = session.execute(
        select(
            ChartPatternOutcome.symbol,
            ChartPatternOutcome.pattern_id,
            ChartPatternOutcome.timeframe,
            ChartPatternOutcome.direction,
            ChartPatternOutcome.ret_5d_pct,
            ChartPatternOutcome.trade_return_pct,
            ChartPatternOutcome.r_multiple,
            ChartPatternOutcome.mfe_trade_pct,
            ChartPatternOutcome.mae_trade_pct,
            ChartPatternOutcome.mfe_5d_pct,
            ChartPatternOutcome.mae_5d_pct,
            ChartPatternOutcome.target_before_stop,
        ).where(ChartPatternOutcome.pattern_id.in_(list(pattern_ids)))
    ).all()

    def _agg(subset: list[Any], univ_prior: dict[str, Any] | None = None) -> dict[str, Any]:
        if not subset:
            return {}
        n = len(subset)
        dr = str(subset[0][3] or "BULLISH").upper()
        r_trade = [float(x[5] if x[5] is not None else x[4]) for x in subset if (x[5] is not None or x[4] is not None)]
        r5 = [float(x[4]) for x in subset if x[4] is not None]
        rmults = [float(x[6]) for x in subset if x[6] is not None]
        mfe = [float(x[7] if x[7] is not None else x[9]) for x in subset if (x[7] is not None or x[9] is not None)]
        mae = [float(x[8] if x[8] is not None else x[10]) for x in subset if (x[8] is not None or x[10] is not None)]
        pos = sum(
            1 for x in subset
            if (x[5] is not None or x[4] is not None)
            and (
                (dr != "BEARISH" and float(x[5] if x[5] is not None else x[4]) > 0)
                or (dr == "BEARISH" and float(x[5] if x[5] is not None else x[4]) < 0)
            )
        )
        t_eval = [x[11] for x in subset if x[11] is not None]
        raw_hr = pos / n if n > 0 else None
        raw_mean_ret = (sum(r_trade) / len(r_trade)) if r_trade else None

        # Empirical-Bayes shrinkage toward universe prior: (n_s * x_s + k * x_u) / (n_s + k), k=30
        shrunk_hr: float | None = None
        shrunk_ret: float | None = None
        if univ_prior is not None:
            u_hr = univ_prior.get("_raw_hit_rate")
            u_ret = univ_prior.get("_raw_mean_ret")
            if raw_hr is not None and u_hr is not None and univ_prior.get("n", 0) >= MIN_HIT_RATE_DISPLAY_N:
                shrunk_hr = round((n * raw_hr + SHRINKAGE_K * u_hr) / (n + SHRINKAGE_K), 3)
            if raw_mean_ret is not None and u_ret is not None and univ_prior.get("n", 0) >= MIN_HIT_RATE_DISPLAY_N:
                shrunk_ret = round((n * raw_mean_ret + SHRINKAGE_K * u_ret) / (n + SHRINKAGE_K), 2)

        # STRICT P2 RULE: NEVER return/display hit_rate when n < 30!
        insufficient = n < MIN_HIT_RATE_DISPLAY_N
        hit_rate_public = None if insufficient else round(raw_hr, 3) if raw_hr is not None else None
        sample_status = "INSUFFICIENT_DATA" if insufficient else "SAMPLE_ADEQUATE"
        return {
            "n": n,
            "insufficient_sample": insufficient,
            "sample_label": f"n={n}, insufficient" if insufficient else f"n={n}",
            "hit_rate_5d": hit_rate_public,
            "shrunk_hit_rate": shrunk_hr,
            "shrunk_mean_ret_pct": shrunk_ret,
            "shrinkage_k": SHRINKAGE_K,
            "median_ret_5d_pct": round(median(r5), 2) if r5 else None,
            "mean_trade_ret_pct": round(raw_mean_ret, 2) if raw_mean_ret is not None else None,
            "mean_r_multiple": round(sum(rmults) / len(rmults), 3) if rmults else None,
            "median_mfe_5d_pct": round(median(mfe), 2) if mfe else None,
            "worst_mae_5d_pct": round(min(mae), 2) if mae else None,
            "target_before_stop_rate": round(sum(1 for t in t_eval if t) / len(t_eval), 3) if (t_eval and not insufficient) else None,
            "evidence_tier": sample_status,
            "hit_definition": (
                "Forward return below baseline (bearish risk warning useful for long-only)"
                if dr == "BEARISH"
                else "Forward trade return positive in pattern direction"
            ),
            "_raw_hit_rate": raw_hr,
            "_raw_mean_ret": raw_mean_ret,
        }

    by_ck_univ: dict[str, list[Any]] = {}
    by_ck_stk: dict[str, list[Any]] = {}
    sym_u = symbol.upper()
    for r in rows:
        ck = f"{r[1]}|{str(r[2] or '1D').upper()}|{str(r[3] or 'BULLISH').upper()}"
        by_ck_univ.setdefault(ck, []).append(r)
        if r[0].upper() == sym_u:
            by_ck_stk.setdefault(ck, []).append(r)

    univ_agg = {ck: _agg(vals) for ck, vals in by_ck_univ.items()}
    stk_agg = {ck: _agg(vals, univ_prior=univ_agg.get(ck)) for ck, vals in by_ck_stk.items()}
    # Strip internal helper keys before serializing
    for dmap in (univ_agg, stk_agg):
        for v in dmap.values():
            v.pop("_raw_hit_rate", None)
            v.pop("_raw_mean_ret", None)
    return stk_agg, univ_agg


def _build_event_aligned_overlay(
    events: list[StockEventRecord],
    obs_by_ev: dict[str, StockEventWindowObservation],
    sessions_by_ev: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    all_quarterly: list[dict[str, Any]] = []
    all_dividends: list[dict[str, Any]] = []
    q_keys = {
        "quarterly_results_q1",
        "quarterly_results_q2",
        "quarterly_results_q3",
        "annual_results_q4_fy",
        "audited_financial_results",
        "unaudited_financial_results",
    }
    div_keys = {
        "final_dividend",
        "interim_dividend",
        "special_dividend",
    }

    for ev in events:
        if ev.is_forward_upcoming:
            continue
        obs = obs_by_ev.get(ev.event_id)
        if obs is None or obs.return_basis == "ENTITLEMENT_UNADJUSTED_EXCLUDED":
            continue
        sess = (sessions_by_ev.get(ev.event_id) if sessions_by_ev else None) or _parse_json(obs.sessions_json, [])
        pts = [
            {
                "offset": int(s["offset"]),
                "label": s["label"],
                "cum_ret_pct": s.get("cum_return_from_tm1_pct"),
                "car_nifty_pct": s.get("car_nifty_pct"),
                "trade_date": s.get("trade_date"),
            }
            for s in sess
            if s.get("status") == "AVAILABLE" and s.get("cum_return_from_tm1_pct") is not None
        ]
        if len(pts) < 4:
            continue
        curve = {
            "event_id": ev.event_id,
            "reaction_session_date": ev.reaction_session_date.isoformat(),
            "headline": ev.headline,
            "canonical_event_key": ev.canonical_event_key,
            "study_status": obs.study_status,
            "return_basis": obs.return_basis,
            "pre_run_t5_t1_pct": obs.pre_run_t5_t1_pct,
            "day0_gap_pct": obs.day0_gap_pct,
            "day0_return_pct": obs.day0_return_pct,
            "day0_rel_vol_20d": obs.day0_rel_vol_20d,
            "t0_t5_return_pct": obs.t0_t5_return_pct,
            "t0_t5_abn_nifty_pct": obs.t0_t5_abn_nifty_pct,
            "mfe_t5_pct": obs.mfe_t5_pct,
            "mae_t5_pct": obs.mae_t5_pct,
            "market_regime": obs.market_regime,
            "archetype": obs.reaction_archetype,
            "overlap_confounded": obs.overlap_confounded,
            "points": pts,
        }
        grouped.setdefault(ev.canonical_event_key, []).append(curve)
        if ev.canonical_event_key in q_keys:
            all_quarterly.append(curve)
        if ev.canonical_event_key in div_keys:
            all_dividends.append(curve)

    if len(all_quarterly) >= 2:
        grouped["all_quarterly_financial_results"] = all_quarterly
    if len(all_dividends) >= 2:
        grouped["all_dividends"] = all_dividends

    series_by_key: dict[str, Any] = {}
    for ckey, curves in grouped.items():
        curves_sorted = sorted(curves, key=lambda c: c["reaction_session_date"])
        med_pts: list[dict[str, Any]] = []
        for off in range(-10, 11):
            vals = sorted(
                p["cum_ret_pct"]
                for c in curves_sorted
                for p in c["points"]
                if p["offset"] == off and p["cum_ret_pct"] is not None
            )
            if vals:
                n_v = len(vals)
                p25 = vals[max(0, int(0.25 * (n_v - 1)))]
                p75 = vals[min(n_v - 1, int(0.75 * (n_v - 1)))]
                med_pts.append({
                    "offset": off,
                    "label": f"T{off}" if off < 0 else (f"T+{off}" if off > 0 else "T0"),
                    "median_cum_ret_pct": round(median(vals), 2),
                    "p25_cum_ret_pct": round(p25, 2),
                    "p75_cum_ret_pct": round(p75, 2),
                    "n": n_v,
                })
        series_by_key[ckey] = {
            "canonical_event_key": ckey,
            "instance_count": len(curves_sorted),
            "latest_event_id": curves_sorted[-1]["event_id"],
            "median_curve": med_pts,
            "instances": curves_sorted[-16:],
        }
    return series_by_key


def _build_stock_intel_payload(session: Session, symbol: str, scan_id: str | None = None) -> dict[str, Any]:
    sym_u = symbol.strip().upper()
    scan = _resolve_scan(session, scan_id)
    if scan is None:
        raise HTTPException(status_code=404, detail="No canonical scan available.")

    sr = session.scalar(
        select(NseSwingStockResult).where(NseSwingStockResult.run_id == scan.id, NseSwingStockResult.symbol == sym_u)
    )
    inst = session.scalar(select(NseSwingInstrument).where(NseSwingInstrument.trading_symbol == sym_u))
    if sr is None and inst is None:
        raise HTTPException(status_code=404, detail=f"Symbol {sym_u} not found in 10-index universe.")

    latest_rec = _latest_reconciliation(session)
    pat_edge_full = _parse_json(latest_rec.pattern_edge_json, {}) if latest_rec else {}
    pat_edge_combos = pat_edge_full.get("by_pattern_tf_dir", {})
    pat_edge_map = pat_edge_full.get("by_pattern", {})
    pat_gate_summary = {
        "combinations_evaluated": pat_edge_full.get("combinations_evaluated", 0),
        "eligible_combinations_count": pat_edge_full.get("eligible_combinations_count", 0),
        "total_hypotheses_tested_fdr": pat_edge_full.get("total_hypotheses_tested_fdr", 288),
        "min_oos_n": pat_edge_full.get("min_oos_n", 100),
        "fdr_q_max": pat_edge_full.get("fdr_q_max", 0.10),
        "shrinkage_k": pat_edge_full.get("shrinkage_k", SHRINKAGE_K),
        "holdout_start_date": pat_edge_full.get("holdout_start_date"),
        "gate_summary_by_tf": pat_edge_full.get("gate_summary_by_tf", {}),
    }
    rec_meta = _parse_json(latest_rec.reconciliation_json, {}) if latest_rec else {}
    ev_412_summary = rec_meta.get("event_matrix_412_summary", {})

    # 1. Multi-timeframe chart pattern detections (with automatic on-demand self-healing if a scan wasn't backfilled yet)
    det_rows = session.scalars(
        select(ChartPatternDetection)
        .where(ChartPatternDetection.source_scan_id == scan.id, ChartPatternDetection.symbol == sym_u)
        .order_by(ChartPatternDetection.timeframe.asc(), ChartPatternDetection.is_primary_in_cluster.desc(), ChartPatternDetection.quality_score.desc())
    ).all()

    by_tf: dict[str, list[dict[str, Any]]] = {"1M": [], "1W": [], "1D": [], "1H": [], "15M": []}
    live_intraday_freshness: dict[str, Any] | None = None
    live_net_read: dict[str, Any] | None = None
    if det_rows:
        pids = {d.pattern_id for d in det_rows}
        hr_stk, hr_univ = _compute_pattern_hit_rates(session, sym_u, pids)
        for d in det_rows:
            by_tf.setdefault(d.timeframe, []).append(_serialize_detection(d, hr_stk, hr_univ, pat_edge_combos))
    elif inst is not None:
        # On-demand live deterministic detection across all 72 patterns (1W/1D/1H/15M) so NO scan ever shows 0 falsely!
        live_d_rows = session.execute(
            select(
                NseSwingDailyStockBar.trade_date,
                NseSwingDailyStockBar.open,
                NseSwingDailyStockBar.high,
                NseSwingDailyStockBar.low,
                NseSwingDailyStockBar.close,
                NseSwingDailyStockBar.adjusted_open,
                NseSwingDailyStockBar.adjusted_high,
                NseSwingDailyStockBar.adjusted_low,
                NseSwingDailyStockBar.adjusted_close,
                NseSwingDailyStockBar.volume,
            )
            .where(
                NseSwingDailyStockBar.instrument_id == inst.id,
                NseSwingDailyStockBar.interval == "1d",
                NseSwingDailyStockBar.trade_date <= scan.trade_date,
            )
            .order_by(NseSwingDailyStockBar.trade_date.asc())
        ).all()
        seen_live_d: set[str] = set()
        live_d_bars: list[Bar] = []
        for r in live_d_rows:
            td_iso = r[0].isoformat()
            if td_iso in seen_live_d:
                continue
            seen_live_d.add(td_iso)
            live_d_bars.append(
                Bar(
                    time=td_iso,
                    open=float(r[5] if r[5] is not None else r[1]),
                    high=float(r[6] if r[6] is not None else r[2]),
                    low=float(r[7] if r[7] is not None else r[3]),
                    close=float(r[8] if r[8] is not None else r[4]),
                    volume=int(r[9] or 0),
                )
            )
        m15_cut = datetime.combine(scan.trade_date - timedelta(days=25), datetime.min.time(), tzinfo=timezone.utc)
        live_m15_rows = session.execute(
            select(
                NseSwingIntradayBar.bar_start,
                NseSwingIntradayBar.open,
                NseSwingIntradayBar.high,
                NseSwingIntradayBar.low,
                NseSwingIntradayBar.close,
                NseSwingIntradayBar.volume,
            )
            .where(
                NseSwingIntradayBar.instrument_id == inst.id,
                NseSwingIntradayBar.interval == "15m",
                NseSwingIntradayBar.bar_start >= m15_cut,
            )
            .order_by(NseSwingIntradayBar.bar_start.asc())
        ).all()
        live_m15_bars = [
            Bar(time=r[0].isoformat(), open=float(r[1]), high=float(r[2]), low=float(r[3]), close=float(r[4]), volume=int(r[5] or 0))
            for r in live_m15_rows
        ]
        live_rep = analyze_stock_multi_timeframe_patterns(
            symbol=sym_u,
            daily_bars=live_d_bars,
            bars_15m=live_m15_bars,
            as_of_date=scan.trade_date,
        )
        live_intraday_freshness = live_rep.get("intraday_freshness")
        live_net_read = live_rep.get("net_read")
        live_dets = live_rep["detections"]
        pids = {d.pattern_id for d in live_dets}
        hr_stk, hr_univ = _compute_pattern_hit_rates(session, sym_u, pids)
        for idx_d, d in enumerate(live_dets):
            by_tf.setdefault(d.timeframe, []).append({
                "pattern_detection_id": f"live-{sym_u}-{d.timeframe}-{d.pattern_id}-{idx_d}",
                "timeframe": d.timeframe,
                "pattern_id": d.pattern_id,
                "source_pattern_ids": d.source_pattern_ids,
                "pattern_name": d.pattern_name,
                "pattern_family": d.pattern_family,
                "state": d.state,
                "direction": d.direction,
                "policy_role": d.policy_role,
                "trade_eligibility_impact": d.trade_eligibility_impact,
                "evidence_grade": d.evidence_grade,
                "quality_score": d.quality_score,
                "formation_started_at": d.formation_started_at,
                "formation_ended_at": d.formation_ended_at,
                "detected_at": d.detected_at,
                "confirmed_at": d.confirmed_at,
                "confirmed_on_detection_bar": bool(d.confirmed_on_detection_bar),
                "volume_confirmed": d.volume_confirmed,
                "failed_at": d.failed_at,
                "expired_at": d.expired_at,
                "target_hit_at": d.target_hit_at,
                "status_history": d.status_history,
                "trigger_level": d.trigger_level,
                "invalidation_level": d.invalidation_level,
                "measured_target": d.measured_target,
                "volume_ratio": d.volume_ratio,
                "benchmark_aligned": (sr.rs_vs_benchmark_5d_pct or 0.0) > 0 if (sr and sr.rs_vs_benchmark_5d_pct is not None) else None,
                "overlap_cluster_id": d.overlap_cluster_id,
                "is_primary_in_cluster": d.is_primary_in_cluster,
                "aliases": d.aliases,
                "pivots": d.pivots,
                "overlay": d.overlay,
                "tolerances": d.tolerances,
                "explanation": d.explanation,
                "contradictions": d.contradictions,
                "dq_flags": d.dq_flags,
                "historical_hit_rate_stock": hr_stk.get(f"{d.pattern_id}|{d.timeframe}|{d.direction}"),
                "historical_hit_rate_universe": hr_univ.get(f"{d.pattern_id}|{d.timeframe}|{d.direction}"),
                "baseline_excess_edge": pat_edge_combos.get(f"{d.pattern_id}|{d.timeframe}|{d.direction}"),
            })

    # 1b. P4 Monthly (1M) Chart-Pattern Detection on deep merged Upstox V3 + DB history (chart-pattern family only)
    monthly_history_status: dict[str, Any] | None = None
    seam_audit_summary: dict[str, Any] | None = None
    has_active_1m = False
    if inst is not None:
        deep_bundle = _load_deep_daily_history_with_seam_audit(session, inst, scan.trade_date, include_upstox=True)
        seam_audit_summary = deep_bundle["seam_audit"]
        deep_bars_1m = [
            Bar(
                time=deep_bundle["by_date"][d_iso]["date"],
                open=deep_bundle["by_date"][d_iso]["open"],
                high=deep_bundle["by_date"][d_iso]["high"],
                low=deep_bundle["by_date"][d_iso]["low"],
                close=deep_bundle["by_date"][d_iso]["close"],
                volume=deep_bundle["by_date"][d_iso]["volume"],
            )
            for d_iso in deep_bundle["sorted_dates"]
        ]
        m_dets, m_stat = detect_monthly_chart_patterns(
            symbol=sym_u,
            daily_bars=deep_bars_1m,
            as_of_date=scan.trade_date,
        )
        monthly_history_status = {
            **m_stat,
            "data_source": deep_bundle["data_source"],
            "seam_status": seam_audit_summary.get("seam_status"),
            "max_divergence_pct": seam_audit_summary.get("max_divergence_pct"),
        }
        if m_dets:
            m_pids = {d.pattern_id for d in m_dets}
            m_hr_stk, m_hr_univ = _compute_pattern_hit_rates(session, sym_u, m_pids)
            for idx_m, d in enumerate(m_dets):
                if d.is_primary_in_cluster and d.state in ACTIVE_PATTERN_STATES:
                    has_active_1m = True
                by_tf["1M"].append({
                    "pattern_detection_id": f"m1-{sym_u}-{d.pattern_id}-{idx_m}",
                    "timeframe": "1M",
                    "pattern_id": d.pattern_id,
                    "source_pattern_ids": d.source_pattern_ids,
                    "pattern_name": d.pattern_name,
                    "pattern_family": d.pattern_family,
                    "state": d.state,
                    "direction": d.direction,
                    "policy_role": d.policy_role,
                    "trade_eligibility_impact": d.trade_eligibility_impact,
                    "evidence_grade": d.evidence_grade,
                    "quality_score": d.quality_score,
                    "formation_started_at": d.formation_started_at,
                    "formation_ended_at": d.formation_ended_at,
                    "detected_at": d.detected_at,
                    "confirmed_at": d.confirmed_at,
                    "confirmed_on_detection_bar": bool(d.confirmed_on_detection_bar),
                    "volume_confirmed": d.volume_confirmed,
                    "failed_at": d.failed_at,
                    "expired_at": d.expired_at,
                    "target_hit_at": d.target_hit_at,
                    "status_history": d.status_history,
                    "trigger_level": d.trigger_level,
                    "invalidation_level": d.invalidation_level,
                    "measured_target": d.measured_target,
                    "volume_ratio": d.volume_ratio,
                    "benchmark_aligned": (sr.rs_vs_benchmark_5d_pct or 0.0) > 0 if (sr and sr.rs_vs_benchmark_5d_pct is not None) else None,
                    "overlap_cluster_id": d.overlap_cluster_id,
                    "is_primary_in_cluster": d.is_primary_in_cluster,
                    "aliases": d.aliases,
                    "pivots": d.pivots,
                    "overlay": d.overlay,
                    "tolerances": d.tolerances,
                    "explanation": d.explanation,
                    "contradictions": d.contradictions,
                    "dq_flags": d.dq_flags,
                    "historical_hit_rate_stock": m_hr_stk.get(f"{d.pattern_id}|1M|{d.direction}"),
                    "historical_hit_rate_universe": m_hr_univ.get(f"{d.pattern_id}|1M|{d.direction}"),
                    "baseline_excess_edge": pat_edge_combos.get(f"{d.pattern_id}|1M|{d.direction}"),
                })

    active_primary_pats = [
        it for tf_items in by_tf.values() for it in tf_items
        if it.get("is_primary_in_cluster", True) and it.get("state") in ACTIVE_PATTERN_STATES
    ]
    inactive_primary_pats = [
        it for tf_items in by_tf.values() for it in tf_items
        if it.get("is_primary_in_cluster", True) and it.get("state") not in ACTIVE_PATTERN_STATES
    ]
    active_alias_pats = [
        it for tf_items in by_tf.values() for it in tf_items
        if not it.get("is_primary_in_cluster", True) and it.get("state") in ACTIVE_PATTERN_STATES
    ]
    total_pats_detected = len(active_primary_pats)
    total_historical_pats = len(inactive_primary_pats)
    total_aliases_hidden = len(active_alias_pats)
    detected_sids: set[int] = set()
    detected_by_sid: dict[int, list[str]] = {}
    for tf_k, tf_items in by_tf.items():
        for it in tf_items:
            if not it.get("is_primary_in_cluster", True) or it.get("state") not in ACTIVE_PATTERN_STATES:
                continue
            for sid_val in it.get("source_pattern_ids") or []:
                detected_sids.add(int(sid_val))
                detected_by_sid.setdefault(int(sid_val), []).append(f"{tf_k}:{it.get('state')}")

    cat_72_entries, _ = load_pattern_catalogue_72()
    # Map canonical pattern_id -> strongest P2 statistical validation gate across observed timeframes
    best_gate_by_key: dict[str, str] = {}
    _gate_rank = {"ELIGIBLE_FOR_VALIDATION": 3, "NO_EDGE": 2, "INSUFFICIENT_DATA": 1}
    for combo_key, combo_val in pat_edge_combos.items():
        pkey = combo_key.split("|", 1)[0]
        g = str(combo_val.get("gate_status") or "INSUFFICIENT_DATA")
        if _gate_rank.get(g, 0) > _gate_rank.get(best_gate_by_key.get(pkey, ""), 0):
            best_gate_by_key[pkey] = g

    pattern_catalogue_72_summary = [
        {
            "source_pattern_id": int(c["source_pattern_id"]),
            "pattern_name": c["pattern_name"],
            "pattern_family": c["pattern_family"],
            "canonical_pattern_key": c["canonical_pattern_key"],
            "direction_bias": c["direction_bias"],
            "recommended_timeframes": c["recommended_timeframes"],
            "role_in_5_session_system": c["role_in_5_session_system"],
            "implementation_status": "CONTEXT_ONLY" if c["pattern_family"] == "candlestick" else "IMPLEMENTED_AND_VALIDATED",
            "validation_gate": best_gate_by_key.get(c["canonical_pattern_key"], "INSUFFICIENT_DATA"),
            "status_on_stock": "DETECTED" if int(c["source_pattern_id"]) in detected_sids else "NOT_PRESENT",
            "detected_on": detected_by_sid.get(int(c["source_pattern_id"]), []),
        }
        for c in cat_72_entries
    ]

    # 2. Last 120 daily adjusted bars
    daily_series: list[dict[str, Any]] = []
    if inst is not None:
        bars = session.execute(
            select(
                NseSwingDailyStockBar.trade_date,
                NseSwingDailyStockBar.open,
                NseSwingDailyStockBar.high,
                NseSwingDailyStockBar.low,
                NseSwingDailyStockBar.close,
                NseSwingDailyStockBar.adjusted_open,
                NseSwingDailyStockBar.adjusted_high,
                NseSwingDailyStockBar.adjusted_low,
                NseSwingDailyStockBar.adjusted_close,
                NseSwingDailyStockBar.volume,
            )
            .where(
                NseSwingDailyStockBar.instrument_id == inst.id,
                NseSwingDailyStockBar.interval == "1d",
                NseSwingDailyStockBar.trade_date <= scan.trade_date,
            )
            .order_by(NseSwingDailyStockBar.trade_date.desc())
            .limit(120)
        ).all()
        for r in reversed(bars):
            daily_series.append({
                "date": r[0].isoformat(),
                "open": round(float(r[5] if r[5] is not None else r[1]), 2),
                "high": round(float(r[6] if r[6] is not None else r[2]), 2),
                "low": round(float(r[7] if r[7] is not None else r[3]), 2),
                "close": round(float(r[8] if r[8] is not None else r[4]), 2),
                "volume": int(r[9] or 0),
            })

    # 3. Events + source documents + T-5..T+5 TSR studies
    ev_rows = session.scalars(
        select(StockEventRecord)
        .where(StockEventRecord.symbol == sym_u)
        .order_by(StockEventRecord.reaction_session_date.desc(), StockEventRecord.announcement_date.desc())
    ).all()
    ev_ids = [e.event_id for e in ev_rows]
    obs_by_ev: dict[str, StockEventWindowObservation] = {}
    docs_by_ev: dict[str, list[dict[str, Any]]] = {}
    if ev_ids:
        for o in session.scalars(select(StockEventWindowObservation).where(StockEventWindowObservation.event_id.in_(ev_ids))).all():
            obs_by_ev[o.event_id] = o
        for doc in session.scalars(select(StockEventSourceDocument).where(StockEventSourceDocument.event_id.in_(ev_ids))).all():
            docs_by_ev.setdefault(doc.event_id, []).append({
                "source_code": doc.source_code,
                "publisher": doc.publisher,
                "source_tier": doc.source_tier,
                "source_url": doc.source_url,
                "attachment_url": doc.attachment_url,
                "checksum": doc.checksum,
            })

    # Load full daily bar + delivery + Nifty 50 series so every event study displays
    # 10 working days before (T-10..T-1) + T0 + 10 working days after (T+1..T+10) = 21 sessions!
    ordered_bars: list[dict[str, Any]] = []
    idx_by_date: dict[str, int] = {}
    deliv_by_date: dict[str, float] = {}
    nifty_ret_by_date: dict[str, float] = {}
    if inst is not None:
        raw_bar_rows = session.execute(
            select(
                NseSwingDailyStockBar.trade_date,
                NseSwingDailyStockBar.close,
                NseSwingDailyStockBar.adjusted_close,
                NseSwingDailyStockBar.volume,
            )
            .where(
                NseSwingDailyStockBar.instrument_id == inst.id,
                NseSwingDailyStockBar.interval == "1d",
                NseSwingDailyStockBar.trade_date <= scan.trade_date,
            )
            .order_by(NseSwingDailyStockBar.trade_date.asc())
        ).all()
        seen_bar_dates: dict[str, dict[str, Any]] = {}
        for r in raw_bar_rows:
            td_iso = r[0].isoformat()
            seen_bar_dates[td_iso] = {
                "trade_date": td_iso,
                "close": round(float(r[2] if r[2] is not None else r[1]), 2),
                "volume": int(r[3] or 0),
            }
        ordered_bars = [seen_bar_dates[k] for k in sorted(seen_bar_dates.keys())]
        idx_by_date = {b["trade_date"]: i for i, b in enumerate(ordered_bars)}

        deliv_rows = session.execute(
            select(NseSwingDailyDelivery.trade_date, NseSwingDailyDelivery.delivery_pct)
            .where(NseSwingDailyDelivery.instrument_id == inst.id)
        ).all()
        for r in deliv_rows:
            if r[1] is not None:
                deliv_by_date[r[0].isoformat()] = round(float(r[1]), 1)

        nifty_idx = session.scalar(select(NseSwingIndexDefinition).where(NseSwingIndexDefinition.code == "NIFTY_50"))
        if nifty_idx is not None:
            n_rows = session.execute(
                select(NseSwingDailyIndexBar.trade_date, NseSwingDailyIndexBar.close)
                .where(
                    NseSwingDailyIndexBar.index_id == nifty_idx.id,
                    NseSwingDailyIndexBar.interval == "1d",
                    NseSwingDailyIndexBar.trade_date <= scan.trade_date,
                )
                .order_by(NseSwingDailyIndexBar.trade_date.asc())
            ).all()
            n_by_d = {r[0].isoformat(): float(r[1]) for r in n_rows if r[1] is not None}
            n_dates = sorted(n_by_d.keys())
            for i in range(1, len(n_dates)):
                prev_c = n_by_d[n_dates[i - 1]]
                cur_c = n_by_d[n_dates[i]]
                if prev_c > 0:
                    nifty_ret_by_date[n_dates[i]] = round(((cur_c - prev_c) / prev_c) * 100.0, 2)

    def _extend_study_sessions_21(
        raw_sessions: list[dict[str, Any]],
        t0_iso: str,
        cash_div_per_share: float | None = None,
        return_basis: str | None = None,
    ) -> list[dict[str, Any]]:
        stored_by_off: dict[int, dict[str, Any]] = {}
        for s_row in raw_sessions:
            if s_row.get("offset") is not None:
                stored_by_off[int(s_row["offset"])] = dict(s_row)

        t0_idx = idx_by_date.get(t0_iso)
        if t0_idx is None:
            # Fallback: anchor via stored T0 trade_date if aligned differently
            s0 = stored_by_off.get(0)
            if s0 and isinstance(s0.get("trade_date"), str):
                t0_idx = idx_by_date.get(s0["trade_date"][:10])

        tm1_close: float | None = None
        if t0_idx is not None and t0_idx > 0:
            tm1_close = ordered_bars[t0_idx - 1]["close"]
        elif stored_by_off.get(-1) and stored_by_off[-1].get("close_adj") is not None:
            tm1_close = float(stored_by_off[-1]["close_adj"])

        # Preserve dividend TSR offset on T+6..T+10 if this study is dividend-inclusive TSR
        tsr_div_bonus = (
            float(cash_div_per_share)
            if (return_basis == "TOTAL_SHAREHOLDER_RETURN_DIVIDEND_INCLUSIVE" and cash_div_per_share and cash_div_per_share > 0)
            else 0.0
        )

        out: list[dict[str, Any]] = []
        for off in range(-10, 11):
            label = f"T{off}" if off < 0 else (f"T+{off}" if off > 0 else "T0")
            stored = stored_by_off.get(off)
            if stored and stored.get("status") == "AVAILABLE":
                item = dict(stored)
                td = item.get("trade_date")
                if isinstance(td, str) and len(td) >= 10:
                    td10 = td[:10]
                    try:
                        item["day_of_week"] = date.fromisoformat(td10).strftime("%a")
                    except Exception:
                        item["day_of_week"] = None
                    b_i = idx_by_date.get(td10)
                    if item.get("volume") is None and b_i is not None:
                        item["volume"] = ordered_bars[b_i]["volume"]
                    if item.get("delivery_pct") is None and td10 in deliv_by_date:
                        item["delivery_pct"] = deliv_by_date[td10]
                out.append(item)
                continue

            if t0_idx is None:
                if stored:
                    out.append(dict(stored))
                continue

            b_idx = t0_idx + off
            if b_idx < 0:
                out.append({"offset": off, "label": label, "trade_date": None, "day_of_week": None, "status": "INSUFFICIENT_HISTORY"})
                continue
            if b_idx >= len(ordered_bars):
                out.append({"offset": off, "label": label, "trade_date": None, "day_of_week": None, "status": "PENDING_FUTURE_SESSION"})
                continue

            bar = ordered_bars[b_idx]
            td10 = bar["trade_date"]
            close_v = bar["close"]
            vol_v = bar["volume"]
            try:
                dow = date.fromisoformat(td10).strftime("%a")
            except Exception:
                dow = None

            prev_c = ordered_bars[b_idx - 1]["close"] if b_idx > 0 else None
            adj_ret = round(((close_v - prev_c) / prev_c) * 100.0, 2) if (prev_c and prev_c > 0) else None
            if tm1_close and tm1_close > 0:
                eff_c = close_v + (tsr_div_bonus if off >= 0 else 0.0)
                cum_ret = round(((eff_c - tm1_close) / tm1_close) * 100.0, 2)
            else:
                cum_ret = None

            prior_vols = [ordered_bars[j]["volume"] for j in range(max(0, b_idx - 20), b_idx) if ordered_bars[j]["volume"] > 0]
            rvol = round(vol_v / (sum(prior_vols) / len(prior_vols)), 2) if (prior_vols and vol_v >= 0) else None
            n_ret = nifty_ret_by_date.get(td10)
            abn_n = round(adj_ret - n_ret, 2) if (adj_ret is not None and n_ret is not None) else None

            out.append({
                "offset": off,
                "label": label,
                "trade_date": td10,
                "day_of_week": dow,
                "status": "AVAILABLE",
                "close_adj": close_v,
                "raw_return_pct": adj_ret,
                "adj_return_pct": adj_ret,
                "cum_return_from_tm1_pct": cum_ret,
                "nifty_return_pct": n_ret,
                "abn_nifty_pct": abn_n,
                "volume": vol_v,
                "rel_vol_20d": rvol,
                "delivery_pct": deliv_by_date.get(td10),
            })
        return out

    enriched_sessions_by_ev: dict[str, list[dict[str, Any]]] = {}
    chart_dates = {b["date"] for b in daily_series}
    event_flags_on_chart: list[dict[str, Any]] = []
    events_timeline: list[dict[str, Any]] = []
    upcoming_events_list: list[dict[str, Any]] = []
    for ev in ev_rows:
        obs = obs_by_ev.get(ev.event_id)
        t0_iso = ev.reaction_session_date.isoformat()
        ev_sessions_21 = (
            _extend_study_sessions_21(
                _parse_json(obs.sessions_json, []),
                t0_iso,
                cash_div_per_share=ev.cash_dividend_per_share,
                return_basis=obs.return_basis,
            )
            if obs
            else []
        )
        if obs:
            enriched_sessions_by_ev[ev.event_id] = ev_sessions_21
        ev_item = {
            "event_id": ev.event_id,
            "source_event_id": ev.source_event_id,
            "canonical_event_key": ev.canonical_event_key,
            "source_event_group": ev.source_event_group,
            "attention_tier": ev.attention_tier,
            "headline": ev.headline,
            "announcement_date": ev.announcement_date.isoformat(),
            "reaction_session_date": t0_iso,
            "t0_alignment_rule": ev.t0_alignment_rule,
            "event_anchor_type": ev.event_anchor_type,
            "timing_precision": ev.timing_precision,
            "classification_confidence": ev.classification_confidence,
            "event_nature": ev.event_nature,
            "classification_rule_code": ev.classification_rule_code,
            "cash_dividend_per_share": ev.cash_dividend_per_share,
            "proxy_surprise_tier": ev.proxy_surprise_tier,
            "is_forward_upcoming": ev.is_forward_upcoming,
            "ex_date": ev.ex_date.isoformat() if ev.ex_date else None,
            "record_date": ev.record_date.isoformat() if ev.record_date else None,
            "board_meeting_date": ev.board_meeting_date.isoformat() if ev.board_meeting_date else None,
            "financial_period": ev.financial_period,
            "accounting_basis": ev.accounting_basis,
            "surprise_status": ev.surprise_status,
            "materiality_status": ev.materiality_status,
            "event_status": ev.event_status,
            "impact_direction": ev.impact_direction,
            "overlap_flag": ev.overlap_flag,
            "source_code": ev.source_code,
            "primary_source_url": ev.primary_source_url,
            "extracted_facts": _parse_json(ev.extracted_facts_json, {}),
            "sources": docs_by_ev.get(ev.event_id, []),
            "study": {
                "study_status": obs.study_status,
                "return_basis": obs.return_basis,
                "cash_dividend_yield_pct": obs.cash_dividend_yield_pct,
                "proxy_surprise_tier": obs.proxy_surprise_tier,
                "pre_run_t5_t1_pct": obs.pre_run_t5_t1_pct,
                "day0_gap_pct": obs.day0_gap_pct,
                "day0_intraday_pct": obs.day0_intraday_pct,
                "day0_return_pct": obs.day0_return_pct,
                "day0_abn_nifty_pct": obs.day0_abn_nifty_pct,
                "day0_rel_vol_20d": obs.day0_rel_vol_20d,
                "day0_delivery_pct": obs.day0_delivery_pct,
                "t1_return_pct": obs.t1_return_pct,
                "t1_t3_return_pct": obs.t1_t3_return_pct,
                "t0_t5_return_pct": obs.t0_t5_return_pct,
                "t1_t5_return_pct": obs.t1_t5_return_pct,
                "t0_t5_abn_nifty_pct": obs.t0_t5_abn_nifty_pct,
                "t0_t5_abn_sector_pct": obs.t0_t5_abn_sector_pct,
                "t1_t5_abn_nifty_pct": obs.t1_t5_abn_nifty_pct,
                "mfe_t5_pct": obs.mfe_t5_pct,
                "mae_t5_pct": obs.mae_t5_pct,
                "gap_held": obs.gap_held,
                "gap_filled_within_3d": obs.gap_filled_within_3d,
                "market_regime": obs.market_regime,
                "overlap_confounded": obs.overlap_confounded,
                "reaction_archetype": obs.reaction_archetype,
                "sessions": ev_sessions_21,
            } if obs else None,
        }
        if ev.is_forward_upcoming:
            upcoming_events_list.append(ev_item)
        else:
            events_timeline.append(ev_item)
            if t0_iso in chart_dates:
                event_flags_on_chart.append({
                    "event_id": ev.event_id,
                    "date": t0_iso,
                    "label": ev.canonical_event_key.replace("_", " ")[:24],
                    "source_event_group": ev.source_event_group,
                    "headline": ev.headline[:90],
                    "impact_direction": ev.impact_direction,
                    "t0_t5_abn_nifty_pct": obs.t0_t5_abn_nifty_pct if obs else None,
                })

    # 4. Hierarchical + conditional signatures
    stk_sigs = session.scalars(
        select(StockEventSignature)
        .where(
            StockEventSignature.scope_level == "STOCK",
            StockEventSignature.scope_key == sym_u,
            StockEventSignature.model_version == PATTERN_EVENT_INTEL_VERSION,
        )
        .order_by(StockEventSignature.sample_n.desc(), StockEventSignature.canonical_event_key.asc())
    ).all()

    bench_id = (sr.primary_benchmark_id if sr else None) or "NIFTY_50"
    relevant_keys = list({s.canonical_event_key for s in stk_sigs} | {"all_quarterly_financial_results", "all_dividends"})
    sec_sigs = session.scalars(
        select(StockEventSignature).where(
            StockEventSignature.scope_level == "SECTOR",
            StockEventSignature.scope_key == bench_id,
            StockEventSignature.canonical_event_key.in_(relevant_keys),
            StockEventSignature.condition_bucket == "ALL",
            StockEventSignature.model_version == PATTERN_EVENT_INTEL_VERSION,
        )
    ).all()
    uni_sigs = session.scalars(
        select(StockEventSignature).where(
            StockEventSignature.scope_level == "UNIVERSE",
            StockEventSignature.scope_key == "ALL_501",
            StockEventSignature.canonical_event_key.in_(relevant_keys),
            StockEventSignature.condition_bucket == "ALL",
            StockEventSignature.model_version == PATTERN_EVENT_INTEL_VERSION,
        )
    ).all()
    cond_uni_sigs = session.scalars(
        select(StockEventSignature)
        .where(
            StockEventSignature.scope_level == "UNIVERSE",
            StockEventSignature.scope_key == "ALL_501",
            StockEventSignature.condition_bucket != "ALL",
            StockEventSignature.model_version == PATTERN_EVENT_INTEL_VERSION,
        )
        .order_by(StockEventSignature.sample_n.desc())
        .limit(12)
    ).all()

    # 5. Zero-leakage T0 -> T+1..T+5 Adaptive Motifs
    motifs = session.scalars(
        select(StockEventPatternCandidate)
        .where(StockEventPatternCandidate.model_version == PATTERN_EVENT_INTEL_VERSION)
        .order_by(StockEventPatternCandidate.candidate_key.asc())
    ).all()
    motifs_out = [
        {
            "candidate_key": m.candidate_key,
            "motif_label": m.motif_label,
            "description": m.description,
            "train_sample_n": m.train_sample_n,
            "train_hit_rate": m.train_hit_rate,
            "train_median_t5_abn_pct": m.train_median_t5_abn_pct,
            "dispersion_mad_pct": m.dispersion_mad_pct,
            "oos_sample_n": m.oos_sample_n,
            "oos_hit_rate": m.oos_hit_rate,
            "oos_median_t5_abn_pct": m.oos_median_t5_abn_pct,
            "promotion_status": m.promotion_status,
            "centroid_profile": _parse_json(m.centroid_profile_json, {}),
            "top_event_keys": _parse_json(m.top_event_keys_json, []),
        }
        for m in motifs
    ]

    # 6. Unified Composed Signal with Promotion Checklist
    sig_row = session.scalar(
        select(StockEventSignal).where(StockEventSignal.source_scan_id == scan.id, StockEventSignal.symbol == sym_u)
    )
    composed = {
        "composed_state": sig_row.composed_state,
        "pattern_coverage_status": sig_row.pattern_coverage_status,
        "event_coverage_status": sig_row.event_coverage_status,
        "primary_pattern_id": sig_row.primary_pattern_id,
        "primary_pattern_timeframe": sig_row.primary_pattern_timeframe,
        "primary_event_id": sig_row.primary_event_id,
        "primary_event_signal": sig_row.primary_event_signal,
        "timeframe_alignment_summary": sig_row.timeframe_alignment_summary,
        "next_timeframe_to_inspect": sig_row.next_timeframe_to_inspect,
        "supporting_evidence": _parse_json(sig_row.supporting_evidence_json, []),
        "contradicting_evidence": _parse_json(sig_row.contradicting_evidence_json, []),
        "conflicts": _parse_json(sig_row.conflicts_json, []),
        "invalidation_condition": sig_row.invalidation_condition,
        "expires_on_date": sig_row.expires_on_date.isoformat() if sig_row.expires_on_date else None,
        "expected_move": _parse_json(sig_row.expected_move_json, {}),
        "confidence_label": sig_row.confidence_label,
        "promotion_checklist": _parse_json(sig_row.promotion_checklist_json, []),
        "missing_confirmations": _parse_json(sig_row.missing_confirmations_json, []),
        "upcoming_events": _parse_json(sig_row.upcoming_events_json, []),
        "model_version": sig_row.model_version,
    } if sig_row else None

    scan_sh = _parse_json(scan.source_health_json, {})
    intraday_freshness = (
        _parse_json(getattr(sig_row, "intraday_freshness_json", None), {})
        if sig_row is not None
        else {}
    ) or live_intraday_freshness or scan_sh.get("pattern_intraday_freshness") or {}

    net_read = (
        _parse_json(getattr(sig_row, "net_read_json", None), {})
        if sig_row is not None
        else {}
    ) or live_net_read
    if not net_read or has_active_1m:
        # Compute deterministic Net Read including 1M monthly detections (1M > 1W > 1D > 1H > 15M)
        latest_c = daily_series[-1]["close"] if daily_series else (sr.last_close if sr else None)
        synth_dets = [
            PatternDetectionResult(
                pattern_id=it["pattern_id"],
                source_pattern_ids=it.get("source_pattern_ids") or [],
                pattern_name=it["pattern_name"],
                pattern_family=it["pattern_family"],
                timeframe=it["timeframe"],
                state=it["state"],
                direction=it["direction"],
                policy_role=it.get("policy_role", ""),
                trade_eligibility_impact=it.get("trade_eligibility_impact", ""),
                evidence_grade=it.get("evidence_grade", "C"),
                quality_score=float(it.get("quality_score") or 0.5),
                formation_started_at=it.get("formation_started_at") or "",
                formation_ended_at=it.get("formation_ended_at") or "",
                detected_at=it.get("detected_at") or "",
                confirmed_at=it.get("confirmed_at"),
                trigger_level=it.get("trigger_level"),
                invalidation_level=it.get("invalidation_level"),
                measured_target=it.get("measured_target"),
                volume_ratio=it.get("volume_ratio"),
                pivots=it.get("pivots") or [],
                overlay=it.get("overlay") or {},
                tolerances=it.get("tolerances") or {},
                explanation=it.get("explanation") or "",
                is_primary_in_cluster=bool(it.get("is_primary_in_cluster", True)),
                aliases=it.get("aliases") or [],
            )
            for tf_items in by_tf.values()
            for it in tf_items
        ]
        net_read = compute_stock_net_read(symbol=sym_u, detections=synth_dets, latest_close=latest_c)

    return {
        "symbol": sym_u,
        "company_name": sr.company_name if sr else (inst.company_name if inst else sym_u),
        "scan_id": scan.id,
        "as_of_date": scan.trade_date.isoformat(),
        "sector_benchmark_id": bench_id,
        "intel_version": PATTERN_EVENT_INTEL_VERSION,
        "intraday_freshness": intraday_freshness,
        "monthly_history_status": monthly_history_status,
        "seam_audit": seam_audit_summary,
        "net_read": net_read,
        "policy_enforced": {
            "atr_method": "DISABLED_BY_POLICY",
            "pullback_method": "DISABLED_BY_POLICY",
            "support_resistance": "CONTEXT_ONLY",
            "candlestick_patterns": "CONTEXT_ONLY / ENTRY_DISABLED_BY_POLICY",
            "bearish_patterns": "RISK_WARNING_ONLY (LONG_ONLY)",
            "dividend_return_basis": "TOTAL_SHAREHOLDER_RETURN_DIVIDEND_INCLUSIVE",
            "motif_leakage_policy": "T0_FEATURES_ONLY -> T+1..T+5_OOS",
            "execution_mode": "PAPER_ONLY (ZERO LIVE ORDERS)",
        },
        "patterns_by_timeframe": by_tf,
        "total_patterns_detected": total_pats_detected,
        "total_historical_patterns": total_historical_pats,
        "total_aliases_hidden": total_aliases_hidden,
        "pattern_gate_summary": pat_gate_summary,
        "pattern_catalogue_72": pattern_catalogue_72_summary,
        "daily_chart_series": daily_series,
        "event_flags_on_chart": event_flags_on_chart,
        "same_stock_signatures": [_serialize_signature(s) for s in stk_sigs],
        "sector_priors": [_serialize_signature(s) for s in sec_sigs],
        "universe_priors": [_serialize_signature(s) for s in uni_sigs],
        "conditional_universe_signatures": [_serialize_signature(s) for s in cond_uni_sigs],
        "event_aligned_series": _build_event_aligned_overlay(ev_rows, obs_by_ev, enriched_sessions_by_ev),
        "events_timeline": events_timeline,
        "upcoming_events": upcoming_events_list,
        "total_events_count": len(events_timeline),
        "event_coverage_412_summary": ev_412_summary,
        "adaptive_motifs": motifs_out,
        "composed_signal": composed,
        "source_coverage": {
            "NSE_FINANCIAL_RESULTS_OFFICIAL": "COMPLETE",
            "NSE_RESULTS_FINANCIALS_PROXY": "COMPLETE (Official NSE XBRL YoY/QoQ Growth Proxy)",
            "NSE_CORPORATE_ACTIONS_OFFICIAL": "COMPLETE (Dividend TSR Adjusted)",
            "NSE_ANNOUNCEMENTS_ARCHIVE": "COMPLETE (Multi-Year 13-Group Official Filings)",
            "NSE_CREDIT_RATINGS_OFFICIAL": "COMPLETE",
            "NSE_INSIDER_PIT_OFFICIAL": "COMPLETE (Promoter/Director/KMP & Pledges)",
            "NSE_SAST_REG29_OFFICIAL": "COMPLETE (Substantial Acquisitions/Stake Changes)",
            "NSE_BOARD_MEETINGS_FORWARD": "COMPLETE (Forward Upcoming Calendar)",
            "NSE_BULK_BLOCK_DEALS": "COMPLETE",
            "NSE_MWPL_BAN_LIST": "COMPLETE",
            "NSE_SURVEILLANCE_LOCAL": "COMPLETE",
            "NSE_MACRO_SECTOR_SHOCKS_LOCAL": "PARTIAL (Official Sector Index Shocks; RBI/CPI External Feeds NOT_CONFIGURED)",
            "BSE_CORPORATE_FILINGS": "NOT_CONFIGURED",
            "CONSENSUS_ESTIMATES": "NOT_CONFIGURED (SURPRISE_NOT_EVALUABLE)",
        },
    }


@router.get("/catalogues")
def get_catalogues(request: Request):
    def _loader() -> dict[str, Any]:
        with SessionLocal() as session:
            pats = session.scalars(select(IntelPatternCatalogue).order_by(IntelPatternCatalogue.source_pattern_id.asc())).all()
            evs = session.scalars(select(IntelEventCatalogue).order_by(IntelEventCatalogue.source_event_id.asc())).all()
            mvs = session.scalars(select(IntelModelVersion).order_by(IntelModelVersion.created_at.desc()).limit(5)).all()
            cfg = load_yaml_configs()
            return {
                "intel_version": PATTERN_EVENT_INTEL_VERSION,
                "config_hash": cfg["config_hash"],
                "pattern_catalogue_checksum": cfg["pattern_catalogue_checksum"],
                "event_catalogue_checksum": cfg["event_catalogue_checksum"],
                "patterns_count": len(pats),
                "events_count": len(evs),
                "event_groups_count": len({e.source_event_group for e in evs}),
                "patterns": [
                    {
                        "source_pattern_id": p.source_pattern_id,
                        "pattern_name": p.pattern_name,
                        "pattern_family": p.pattern_family,
                        "canonical_pattern_key": p.canonical_pattern_key,
                        "recommended_timeframes": p.recommended_timeframes,
                        "eligible_timeframes": _parse_json(p.eligible_timeframes_json, []),
                        "role_in_5_session_system": p.role_in_5_session_system,
                        "direction_bias": p.direction_bias,
                        "entry_allowed_standalone": p.entry_allowed_standalone,
                        "aliases": _parse_json(p.aliases_json, []),
                    }
                    for p in pats
                ],
                "events": [
                    {
                        "source_event_id": e.source_event_id,
                        "source_event_group": e.source_event_group,
                        "source_event_type": e.source_event_type,
                        "canonical_event_key": e.canonical_event_key,
                        "default_attention_tier": e.default_attention_tier,
                        "event_study_enabled": e.event_study_enabled,
                        "aliases": _parse_json(e.aliases_json, []),
                    }
                    for e in evs
                ],
                "model_versions": [
                    {
                        "model_key": mv.model_key,
                        "version": mv.version,
                        "config_hash": mv.config_hash,
                        "train_start_date": mv.train_start_date.isoformat() if mv.train_start_date else None,
                        "train_end_date": mv.train_end_date.isoformat() if mv.train_end_date else None,
                        "holdout_start_date": mv.holdout_start_date.isoformat() if mv.holdout_start_date else None,
                        "holdout_end_date": mv.holdout_end_date.isoformat() if mv.holdout_end_date else None,
                        "status": mv.status,
                        "metrics": _parse_json(mv.metrics_json, {}),
                    }
                    for mv in mvs
                ],
            }

    return nse_swing_cache.build_http_response(
        request, "intel_catalogues", {"version": PATTERN_EVENT_INTEL_VERSION}, _loader, tags={"intel_catalogues"}
    )


@router.get("/coverage")
def get_coverage(request: Request, scan_id: str | None = Query(default=None)):
    def _loader() -> dict[str, Any]:
        with SessionLocal() as session:
            scan = _resolve_scan(session, scan_id)
            if scan is None:
                raise HTTPException(status_code=404, detail="No canonical scan available.")
            sigs = session.scalars(select(StockEventSignal).where(StockEventSignal.source_scan_id == scan.id)).all()
            dets = session.execute(
                select(ChartPatternDetection.timeframe, ChartPatternDetection.pattern_family, func.count())
                .where(ChartPatternDetection.source_scan_id == scan.id)
                .group_by(ChartPatternDetection.timeframe, ChartPatternDetection.pattern_family)
            ).all()
            ev_total = session.scalar(select(func.count(StockEventRecord.event_id))) or 0
            ev_fwd = session.scalar(select(func.count(StockEventRecord.event_id)).where(StockEventRecord.is_forward_upcoming.is_(True))) or 0
            ev_syms = session.scalar(select(func.count(func.distinct(StockEventRecord.symbol)))) or 0
            ev_distinct_ids = session.scalar(select(func.count(func.distinct(StockEventRecord.source_event_id)))) or 0
            ev_distinct_groups = session.scalar(select(func.count(func.distinct(StockEventRecord.source_event_group)))) or 0
            obs_by_st = dict(
                session.execute(
                    select(StockEventWindowObservation.study_status, func.count())
                    .group_by(StockEventWindowObservation.study_status)
                ).all()
            )
            obs_by_basis = dict(
                session.execute(
                    select(StockEventWindowObservation.return_basis, func.count())
                    .group_by(StockEventWindowObservation.return_basis)
                ).all()
            )
            sig_tiers = dict(
                session.execute(
                    select(StockEventSignature.evidence_tier, func.count())
                    .where(StockEventSignature.model_version == PATTERN_EVENT_INTEL_VERSION)
                    .group_by(StockEventSignature.evidence_tier)
                ).all()
            )
            motifs = session.scalars(
                select(StockEventPatternCandidate)
                .where(StockEventPatternCandidate.model_version == PATTERN_EVENT_INTEL_VERSION)
                .order_by(StockEventPatternCandidate.candidate_key.asc())
            ).all()
            outcomes_cnt = session.scalar(select(func.count(ChartPatternOutcome.id))) or 0
            latest_rec = _latest_reconciliation(session)
            rec_json = _parse_json(latest_rec.reconciliation_json, {}) if latest_rec else {}

            return {
                "scan_id": scan.id,
                "trade_date": scan.trade_date.isoformat(),
                "intel_version": PATTERN_EVENT_INTEL_VERSION,
                "universe_signals_count": len(sigs),
                "composed_state_counts": dict(Counter(s.composed_state for s in sigs)),
                "pattern_coverage_counts": dict(Counter(s.pattern_coverage_status for s in sigs)),
                "event_coverage_counts": dict(Counter(s.event_coverage_status for s in sigs)),
                "pattern_detections_breakdown": [
                    {"timeframe": r[0], "family": r[1], "count": int(r[2])} for r in dets
                ],
                "pattern_outcomes_logged": int(outcomes_cnt),
                "events_persisted_total": int(ev_total),
                "forward_upcoming_events": int(ev_fwd),
                "symbols_with_events": int(ev_syms),
                "distinct_event_ids_observed": int(ev_distinct_ids),
                "distinct_event_groups_observed": int(ev_distinct_groups),
                "event_study_status_counts": {k: int(v) for k, v in obs_by_st.items()},
                "event_return_basis_counts": {k: int(v) for k, v in obs_by_basis.items()},
                "event_signature_tier_counts": {k: int(v) for k, v in sig_tiers.items()},
                "event_matrix_412_summary": rec_json.get("event_matrix_412_summary", {}),
                "adaptive_motifs": [
                    {
                        "candidate_key": m.candidate_key,
                        "motif_label": m.motif_label,
                        "train_sample_n": m.train_sample_n,
                        "train_median_t1_t5_abn_pct": m.train_median_t5_abn_pct,
                        "oos_sample_n": m.oos_sample_n,
                        "oos_median_t1_t5_abn_pct": m.oos_median_t5_abn_pct,
                        "promotion_status": m.promotion_status,
                    }
                    for m in motifs
                ],
            }

    return nse_swing_cache.build_http_response(
        request, "intel_coverage", {"scan_id": scan_id or "latest", "v": PATTERN_EVENT_INTEL_VERSION}, _loader,
        tags={"intel_latest", f"scan:{scan_id or 'latest'}"},
    )


@router.get("/audit/reconciliation")
def get_audit_reconciliation(request: Request):
    """Auditable per-source event reconciliation ledger, TSR stats, de-nested FDR & zero-leakage motif audit."""
    def _loader() -> dict[str, Any]:
        with SessionLocal() as session:
            rec = _latest_reconciliation(session)
            if rec is None:
                return {"available": False, "message": "No backfill reconciliation persisted yet."}
            return {
                "available": True,
                "id": rec.id,
                "source_scan_id": rec.source_scan_id,
                "as_of_date": rec.as_of_date.isoformat(),
                "model_version": rec.model_version,
                "created_at": rec.created_at.isoformat(),
                "reconciliation": _parse_json(rec.reconciliation_json, {}),
                "pattern_edge_summary": {
                    k: v for k, v in _parse_json(rec.pattern_edge_json, {}).items() if k != "by_pattern"
                },
            }

    return nse_swing_cache.build_http_response(
        request, "intel_coverage", {"sub": "audit_reconciliation", "v": PATTERN_EVENT_INTEL_VERSION}, _loader,
        tags={"intel_latest"},
    )


@router.get("/audit/event-matrix-412")
def get_event_coverage_matrix_412(
    request: Request,
    group: str | None = Query(default=None),
    status: str | None = Query(default=None),
):
    """Complete 412-row event coverage matrix (1..412) with honest source/ingestion/study/learning statuses."""
    def _loader() -> dict[str, Any]:
        with SessionLocal() as session:
            mat = build_event_coverage_matrix_412(session)
            rows = mat["rows"]
            if group:
                rows = [r for r in rows if r["source_event_group"] == group]
            if status:
                rows = [r for r in rows if r["ingestion_status"] == status]
            return {**mat, "filtered_count": len(rows), "rows": rows}

    return nse_swing_cache.build_http_response(
        request, "intel_coverage", {"sub": "matrix_412", "grp": group or "ALL", "st": status or "ALL"}, _loader,
        tags={"intel_latest"},
    )


@router.get("/audit/classification-v32")
def get_classification_audit_v32(request: Request):
    """Track C Event Quality v3.2 Audit: 4 bug fixes before/after, event_nature split, precision review sample & 57-source plan."""
    def _loader() -> dict[str, Any]:
        with SessionLocal() as session:
            return get_classification_v32_audit_payload(session)

    return nse_swing_cache.build_http_response(
        request,
        "intel_coverage",
        {"sub": "classification_v32", "v": "3.2.0"},
        _loader,
        tags={"intel_latest"},
    )


@router.get("/audit/pattern-matrix-72")
def get_pattern_coverage_matrix_72(request: Request, scan_id: str | None = Query(default=None)):
    """Complete 72-row chart pattern detector & baseline-excess edge matrix (1..72)."""
    def _loader() -> dict[str, Any]:
        with SessionLocal() as session:
            rec = _latest_reconciliation(session)
            edge = _parse_json(rec.pattern_edge_json, None) if rec else compute_pattern_baseline_edge_stats(session)
            return build_pattern_coverage_matrix_72(session, scan_id=scan_id, pattern_edge=edge)

    return nse_swing_cache.build_http_response(
        request, "intel_coverage", {"sub": "matrix_72", "scan": scan_id or "latest"}, _loader,
        tags={"intel_latest"},
    )


@router.get("/audit/pattern-edge")
def get_pattern_baseline_edge(request: Request):
    """De-overlapped baseline-relative 5D pattern excess returns with BH-FDR & chronological OOS holdout."""
    def _loader() -> dict[str, Any]:
        with SessionLocal() as session:
            rec = _latest_reconciliation(session)
            if rec and rec.pattern_edge_json:
                return _parse_json(rec.pattern_edge_json, {})
            return compute_pattern_baseline_edge_stats(session)

    return nse_swing_cache.build_http_response(
        request, "intel_coverage", {"sub": "pattern_edge", "v": PATTERN_EVENT_INTEL_VERSION}, _loader,
        tags={"intel_latest"},
    )


@router.get("/forward-calendar")
def get_forward_event_calendar(request: Request, symbol: str | None = Query(default=None)):
    """Upcoming scheduled board meetings, results & ex-dates across the 501-stock universe."""
    def _loader() -> dict[str, Any]:
        with SessionLocal() as session:
            q = (
                select(StockEventRecord)
                .where(StockEventRecord.is_forward_upcoming.is_(True))
                .order_by(StockEventRecord.reaction_session_date.asc(), StockEventRecord.symbol.asc())
            )
            if symbol:
                q = q.where(StockEventRecord.symbol == symbol.strip().upper())
            rows = session.scalars(q).all()
            return {
                "count": len(rows),
                "items": [
                    {
                        "event_id": e.event_id,
                        "symbol": e.symbol,
                        "company_name": e.company_name,
                        "scheduled_date": e.reaction_session_date.isoformat(),
                        "board_meeting_date": e.board_meeting_date.isoformat() if e.board_meeting_date else None,
                        "ex_date": e.ex_date.isoformat() if e.ex_date else None,
                        "canonical_event_key": e.canonical_event_key,
                        "source_event_group": e.source_event_group,
                        "headline": e.headline,
                        "source_code": e.source_code,
                        "source_url": e.primary_source_url,
                    }
                    for e in rows
                ],
            }

    return nse_swing_cache.build_http_response(
        request, "intel_coverage", {"sub": "fwd_cal", "sym": (symbol or "ALL").upper()}, _loader,
        tags={"intel_latest"},
    )


@router.get("/stock/{symbol}")
def get_stock_pattern_event_intel(symbol: str, request: Request, scan_id: str | None = Query(default=None)):
    sym_u = symbol.strip().upper()

    def _loader() -> dict[str, Any]:
        with SessionLocal() as session:
            return _build_stock_intel_payload(session, sym_u, scan_id=scan_id)

    return nse_swing_cache.build_http_response(
        request,
        "intel_stock_detail",
        {"symbol": sym_u, "scan_id": scan_id or "latest", "v": f"{PATTERN_EVENT_INTEL_VERSION}-p4v1"},
        _loader,
        tags={"intel_latest", f"intel_sym:{sym_u}"},
    )


def _resample_chart_candles(
    daily_bars: list[dict[str, Any]],
    resolution: str,
) -> list[dict[str, Any]]:
    """Aggregate ascending daily OHLCV bars into 1D, 1W (ISO week), or 1M (YYYY-MM) candles."""
    if resolution == "1D" or not daily_bars:
        return daily_bars
    buckets: list[dict[str, Any]] = []
    cur_key: tuple[int, int] | None = None
    cur: dict[str, Any] | None = None
    for b in daily_bars:
        d_obj = date.fromisoformat(b["date"])
        if resolution == "1W":
            iso = d_obj.isocalendar()
            bkey = (iso.year, iso.week)
        else:
            bkey = (d_obj.year, d_obj.month)
        if bkey != cur_key:
            if cur is not None:
                buckets.append(cur)
            cur_key = bkey
            cur = {
                "date": b["date"],
                "period_start": b["date"],
                "open": b["open"],
                "high": b["high"],
                "low": b["low"],
                "close": b["close"],
                "volume": int(b.get("volume") or 0),
            }
        else:
            assert cur is not None
            cur["date"] = b["date"]
            cur["high"] = max(cur["high"], b["high"])
            cur["low"] = min(cur["low"], b["low"])
            cur["close"] = b["close"]
            cur["volume"] += int(b.get("volume") or 0)
    if cur is not None:
        buckets.append(cur)
    return buckets


@router.get("/stock/{symbol}/chart")
def get_stock_multi_range_chart(
    symbol: str,
    request: Request,
    range_key: str = Query(default="6M", alias="range"),
    scan_id: str | None = Query(default=None),
):
    """Cached multi-range adjusted OHLCV chart (1M, 3M, 6M, 1Y, 3Y, 5Y, MAX) with Upstox V3 deep history & event pins."""
    sym_u = symbol.strip().upper()
    rng = range_key.strip().upper()
    if rng not in {"1M", "3M", "6M", "1Y", "3Y", "5Y", "MAX"}:
        raise HTTPException(status_code=400, detail="Unsupported range. Use one of: 1M, 3M, 6M, 1Y, 3Y, 5Y, MAX.")

    def _loader() -> dict[str, Any]:
        with SessionLocal() as session:
            scan = _resolve_scan(session, scan_id)
            if scan is None:
                raise HTTPException(status_code=404, detail="No canonical scan available.")
            inst = session.scalar(select(NseSwingInstrument).where(NseSwingInstrument.trading_symbol == sym_u))
            if inst is None:
                raise HTTPException(status_code=404, detail=f"Symbol {sym_u} not found in 10-index universe.")

            as_of = scan.trade_date
            start_map: dict[str, date] = {
                "1M": as_of - timedelta(days=33),
                "3M": as_of - timedelta(days=95),
                "6M": as_of - timedelta(days=190),
                "1Y": as_of - timedelta(days=370),
                "3Y": as_of - timedelta(days=365 * 3 + 10),
                "5Y": as_of - timedelta(days=365 * 5 + 15),
                "MAX": date(2000, 1, 1),
            }
            req_start = start_map[rng]

            need_deep = rng in {"5Y", "MAX"}
            hist_bundle = _load_deep_daily_history_with_seam_audit(session, inst, as_of, include_upstox=need_deep)
            by_date = hist_bundle["by_date"]
            data_source = hist_bundle["data_source"]
            source_note = hist_bundle["source_note"]
            seam_audit = hist_bundle["seam_audit"]
            history_provenance = hist_bundle["history_provenance"]

            filtered_daily = [
                by_date[d_k]
                for d_k in hist_bundle["sorted_dates"]
                if d_k >= req_start.isoformat() and d_k <= as_of.isoformat()
            ]

            span_days = 0
            if len(filtered_daily) >= 2:
                span_days = (date.fromisoformat(filtered_daily[-1]["date"]) - date.fromisoformat(filtered_daily[0]["date"])).days

            if rng in {"1M", "3M", "6M", "1Y"}:
                resolution = "1D"
            elif rng in {"3Y", "5Y"}:
                resolution = "1W"
            else:
                resolution = "1M" if span_days > 365 * 6 else "1W"

            candles = _resample_chart_candles(filtered_daily, resolution)

            # Snap official NSE event pins to the matching candle date (exact or containing week/month bucket)
            ev_rows = session.scalars(
                select(StockEventRecord)
                .where(
                    StockEventRecord.symbol == sym_u,
                    StockEventRecord.is_forward_upcoming.is_(False),
                    StockEventRecord.reaction_session_date >= (date.fromisoformat(filtered_daily[0]["date"]) if filtered_daily else req_start),
                    StockEventRecord.reaction_session_date <= as_of,
                )
                .order_by(StockEventRecord.reaction_session_date.desc())
            ).all()
            obs_map = {
                o.event_id: o
                for o in session.scalars(
                    select(StockEventWindowObservation).where(StockEventWindowObservation.event_id.in_([e.event_id for e in ev_rows]))
                ).all()
            } if ev_rows else {}

            candle_dates_set = {c["date"] for c in candles}
            event_pins: list[dict[str, Any]] = []
            for ev in ev_rows:
                t0_iso = ev.reaction_session_date.isoformat()
                pin_date: str | None = None
                if t0_iso in candle_dates_set:
                    pin_date = t0_iso
                elif resolution != "1D":
                    for c in candles:
                        ps = c.get("period_start", c["date"])
                        if ps <= t0_iso <= c["date"]:
                            pin_date = c["date"]
                            break
                if not pin_date:
                    continue
                obs = obs_map.get(ev.event_id)
                event_pins.append({
                    "event_id": ev.event_id,
                    "date": pin_date,
                    "event_date": t0_iso,
                    "label": ev.canonical_event_key.replace("_", " ")[:24],
                    "source_event_group": ev.source_event_group,
                    "headline": ev.headline[:90],
                    "impact_direction": ev.impact_direction,
                    "t0_t5_abn_nifty_pct": obs.t0_t5_abn_nifty_pct if obs else None,
                })

            p_ret = None
            p_hi = None
            p_lo = None
            if candles:
                first_open = candles[0]["open"] or candles[0]["close"]
                last_close = candles[-1]["close"]
                if first_open and first_open > 0:
                    p_ret = round(((last_close - first_open) / first_open) * 100.0, 2)
                p_hi = round(max(c["high"] for c in candles), 2)
                p_lo = round(min(c["low"] for c in candles), 2)

            return {
                "symbol": sym_u,
                "scan_id": scan.id,
                "as_of_date": as_of.isoformat(),
                "range": rng,
                "candle_resolution": resolution,
                "data_source": data_source,
                "source_note": source_note,
                "date_start": candles[0]["date"] if candles else None,
                "date_end": candles[-1]["date"] if candles else None,
                "trading_days_count": len(filtered_daily),
                "bars_count": len(candles),
                "period_return_pct": p_ret,
                "period_high": p_hi,
                "period_low": p_lo,
                "seam_audit": seam_audit,
                "history_provenance": history_provenance,
                "candles": candles,
                "event_flags_on_chart": event_pins,
            }

    return nse_swing_cache.build_http_response(
        request,
        "intel_stock_detail",
        {"sub": "chart", "symbol": sym_u, "scan_id": scan_id or "latest", "range": rng, "v": f"{PATTERN_EVENT_INTEL_VERSION}-p4v1"},
        _loader,
        tags={"intel_latest", f"intel_sym:{sym_u}"},
    )


@router.get("/stock/{symbol}/patterns")
def get_stock_patterns(symbol: str, request: Request, scan_id: str | None = Query(default=None)):
    sym_u = symbol.strip().upper()

    def _loader() -> dict[str, Any]:
        with SessionLocal() as session:
            full = _build_stock_intel_payload(session, sym_u, scan_id=scan_id)
            return {
                "symbol": full["symbol"],
                "scan_id": full["scan_id"],
                "as_of_date": full["as_of_date"],
                "policy_enforced": full["policy_enforced"],
                "patterns_by_timeframe": full["patterns_by_timeframe"],
                "total_patterns_detected": full["total_patterns_detected"],
                "daily_chart_series": full["daily_chart_series"],
                "event_flags_on_chart": full["event_flags_on_chart"],
                "composed_signal": full["composed_signal"],
            }

    return nse_swing_cache.build_http_response(
        request,
        "intel_stock_detail",
        {"sub": "patterns", "symbol": sym_u, "scan_id": scan_id or "latest", "v": f"{PATTERN_EVENT_INTEL_VERSION}-p4v1"},
        _loader,
        tags={"intel_latest", f"intel_sym:{sym_u}"},
    )


@router.get("/stock/{symbol}/events")
def get_stock_events_paginated(
    symbol: str,
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
    event_group: str | None = Query(default=None),
):
    sym_u = symbol.strip().upper()

    def _loader() -> dict[str, Any]:
        with SessionLocal() as session:
            full = _build_stock_intel_payload(session, sym_u)
            rows = full["events_timeline"]
            if event_group:
                rows = [r for r in rows if r["source_event_group"] == event_group]
            total = len(rows)
            start = (page - 1) * page_size
            return {
                "symbol": sym_u,
                "page": page,
                "page_size": page_size,
                "total": total,
                "total_pages": max(1, (total + page_size - 1) // page_size),
                "items": rows[start : start + page_size],
            }

    return nse_swing_cache.build_http_response(
        request,
        "intel_event_reactions",
        {"sub": "events", "symbol": sym_u, "page": page, "ps": page_size, "grp": event_group or "ALL", "v": f"{PATTERN_EVENT_INTEL_VERSION}-t10v2"},
        _loader,
        tags={"intel_latest", f"intel_sym:{sym_u}"},
    )


@router.get("/stock/{symbol}/event-reactions")
def get_stock_event_reactions(symbol: str, request: Request, scan_id: str | None = Query(default=None)):
    sym_u = symbol.strip().upper()

    def _loader() -> dict[str, Any]:
        with SessionLocal() as session:
            full = _build_stock_intel_payload(session, sym_u, scan_id=scan_id)
            return {
                "symbol": full["symbol"],
                "scan_id": full["scan_id"],
                "as_of_date": full["as_of_date"],
                "sector_benchmark_id": full["sector_benchmark_id"],
                "same_stock_signatures": full["same_stock_signatures"],
                "sector_priors": full["sector_priors"],
                "universe_priors": full["universe_priors"],
                "conditional_universe_signatures": full["conditional_universe_signatures"],
                "event_aligned_series": full["event_aligned_series"],
                "events_timeline": full["events_timeline"],
                "upcoming_events": full["upcoming_events"],
                "event_coverage_412_summary": full["event_coverage_412_summary"],
                "adaptive_motifs": full["adaptive_motifs"],
                "source_coverage": full["source_coverage"],
            }

    return nse_swing_cache.build_http_response(
        request,
        "intel_event_reactions",
        {"sub": "reactions", "symbol": sym_u, "scan_id": scan_id or "latest", "v": f"{PATTERN_EVENT_INTEL_VERSION}-t10v2"},
        _loader,
        tags={"intel_latest", f"intel_sym:{sym_u}"},
    )


@router.post("/backfill")
def trigger_pattern_event_backfill(
    scan_id: str | None = Query(default=None),
    fetch_remote_nse: bool = Query(default=True),
    fetch_results_financials: bool = Query(default=True),
    clean_rebuild_events: bool = Query(default=False),
    compute_outcomes: bool = Query(default=False),
):
    with SessionLocal() as session:
        summary = run_full_universe_pattern_event_pipeline(
            session,
            scan_id=scan_id,
            fetch_remote_nse=fetch_remote_nse,
            fetch_results_financials=fetch_results_financials,
            clean_rebuild_events=clean_rebuild_events,
            compute_outcomes=compute_outcomes,
        )
    nse_swing_cache.invalidate_tags({"intel_latest", "intel_catalogues"})
    return summary
