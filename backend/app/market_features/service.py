"""Phase 2 Feature Calculation Orchestrator — EOD, Incremental, Replay & Worker Recovery (Section 18).

Guarantees:
- Deterministic, versioned, immutable run-linked snapshots with data revision lineage.
- Zero N+1 DB queries: loads entire universe inputs in O(1) batched SQL queries.
- Every universe member receives a persisted outcome row (COMPLETE / PARTIAL_FEATURES /
  INSUFFICIENT_HISTORY / BLOCKED_UPSTREAM / INVALID_INPUT).
- Bounded batched transactions with per-stage & per-partition checkpoints (`FeatureRunCheckpoint`).
- Worker crash/restart resumes from last committed checkpoint without duplicating rows.
- Per-stock exceptions are isolated and never abort the universe run.
- Never labels a partial run `COMPLETED`.
- Corrections to older source data trigger downstream replay creating a new `data_revision`
  while preserving prior audited snapshots.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import desc, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.market_features.benchmarks import (
    compute_compounded_peer_basket_returns,
    resolve_primary_benchmark_p2,
)
from app.market_features.breadth import compute_all_breadth_snapshots
from app.market_features.breakouts import compute_breakout_features
from app.market_features.config import Phase2Config, load_phase2_config
from app.market_features.contracts import (
    BenchmarkType,
    BreakoutState,
    DeliveryState,
    FeatureRunStatus,
    FeatureRunType,
    FeatureStatus,
    StockOutcomeStatus,
)
from app.market_features.data_access import (
    load_batched_intraday_bars,
    load_batched_phase1_inputs,
    load_point_in_time_universe,
)
from app.market_features.delivery_features import compute_delivery_features
from app.market_features.feature_registry import sync_feature_registry
from app.market_features.market_regime import classify_market_regime
from app.market_features.models import (
    FeatureCalculationRun,
    FeatureQualityLedger,
    FeatureRunCheckpoint,
    IndexDailyFeatureSnapshot,
    MarketBreadthSnapshot,
    MarketRegimeSnapshot,
    PeerBasketSnapshot,
    StockDailyFeatureSnapshot,
    StockIntradayFeatureSnapshot,
    SupportResistanceReferenceLevel,
)
from app.market_features.momentum import compute_momentum_indicators
from app.market_features.moving_averages import compute_moving_averages
from app.market_features.price_structure import compute_price_structure
from app.market_features.quality import prepare_validated_price_series
from app.market_features.reference_levels import compute_reference_levels
from app.market_features.relative_strength import compute_relative_strength
from app.market_features.returns import compute_returns_and_roc
from app.market_features.volume_features import compute_volume_features
from app.market_features.vwap_orb import compute_intraday_observations
from app.services.nse_swing.calendar_service import IST, default_calendar
from app.services.nse_swing.config_loader import ALLOWED_INDICES, INDEX_METADATA
from app.storage.database import SessionLocal

logger = logging.getLogger("market_lab.market_features")

_P2_BG_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="p2_features")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _dec(val: float | int | None, places: int = 8) -> Decimal | None:
    if val is None:
        return None
    return Decimal(str(round(float(val), places)))


def _compute_watermark_hash(watermarks: dict[str, Any]) -> str:
    raw = json.dumps(watermarks, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def compute_index_feature_bundle(
    code: str,
    raw_bars: list[dict[str, Any]],
    *,
    session_date: date,
    cfg: Phase2Config,
) -> dict[str, Any]:
    """Compute all Phase 2 Section 9.1 features for one configured Nifty index."""
    meta = INDEX_METADATA[code]
    vs = prepare_validated_price_series(
        raw_bars,
        session_date=session_date,
        preferred_basis="RAW_UNADJUSTED",
        allow_raw_when_no_unverified_action=True,
        is_index=True,
    )
    if not vs.is_valid_for_session:
        return {
            "index_code": code,
            "display_name": meta["display_name"],
            "index_kind": meta["index_kind"],
            "input_valid": False,
            "price_basis": vs.price_basis,
            "history_sessions": len(vs.bars),
            "close": None,
            "closes_tail": [],
            "returns": {f"{k}d": {"value": None, "status": vs.input_status} for k in (1, 3, 5, 10, 20)},
            "moving_averages": {},
            "breakout": {"references": {}},
            "overall_status": (
                StockOutcomeStatus.BLOCKED_UPSTREAM.value
                if vs.input_status == FeatureStatus.SOURCE_MISSING.value
                else StockOutcomeStatus.INVALID_INPUT.value
            ),
            "feature_coverage_pct": 0.0,
            "statuses": {"series": vs.input_status},
            "warnings": vs.warnings,
        }

    bars = vs.bars
    closes = [b["close"] for b in bars]
    ret_out = compute_returns_and_roc(bars, price_basis=vs.price_basis)
    ma_out = compute_moving_averages(closes)
    bk_out = compute_breakout_features(
        bars,
        volume_ratio_20d_mean=None,
        required_sessions_for_252d=cfg.required_sessions_for_252d,
    )

    all_statuses = {**ret_out["statuses"], **ma_out["statuses"], **bk_out["statuses"]}
    applicable = [v for v in all_statuses.values() if v != FeatureStatus.NOT_APPLICABLE.value]
    avail = sum(1 for v in applicable if v == FeatureStatus.AVAILABLE.value)
    cov_pct = round((avail / float(len(applicable))) * 100.0, 2) if applicable else 0.0

    overall = (
        StockOutcomeStatus.COMPLETE.value
        if cov_pct == 100.0
        else (
            StockOutcomeStatus.INSUFFICIENT_HISTORY.value
            if len(bars) < 50
            else StockOutcomeStatus.PARTIAL_FEATURES.value
        )
    )

    return {
        "index_code": code,
        "display_name": meta["display_name"],
        "index_kind": meta["index_kind"],
        "input_valid": True,
        "price_basis": vs.price_basis,
        "history_sessions": len(bars),
        "close": round(closes[-1], 4),
        "closes_tail": closes[-6:],
        "dates": [b["trade_date"] for b in bars],
        "returns": ret_out["returns"],
        "moving_averages": ma_out,
        "breakout": bk_out,
        "overall_status": overall,
        "feature_coverage_pct": cov_pct,
        "statuses": all_statuses,
        "warnings": vs.warnings,
    }


def _build_prior_universe_breadth_map(
    session: Session,
    *,
    session_date: date,
    feature_set_version: str,
) -> dict[int, float | None]:
    """Fetch pct_above_ema20 from 1, 3, and 5 prior completed sessions for breadth-change deltas."""
    rows = session.scalars(
        select(MarketBreadthSnapshot)
        .where(
            MarketBreadthSnapshot.scope == "SELECTED_UNIVERSE",
            MarketBreadthSnapshot.index_code_key == "ALL",
            MarketBreadthSnapshot.feature_set_version == feature_set_version,
            MarketBreadthSnapshot.is_active.is_(True),
            MarketBreadthSnapshot.session_date < session_date,
        )
        .order_by(desc(MarketBreadthSnapshot.session_date))
        .limit(5)
    ).all()
    out: dict[int, float | None] = {}
    for offset in (1, 3, 5):
        if len(rows) >= offset and rows[offset - 1].pct_above_ema20 is not None:
            out[offset] = float(rows[offset - 1].pct_above_ema20)
        else:
            out[offset] = None
    return out


class MarketFeatureEngineService:
    """Orchestrates deterministic Phase 2 calculation runs, replays, and coverage diagnostics."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker | None = None,
        cfg: Phase2Config | None = None,
        code_release: str = "track-b-p2-v2.0.0",
    ) -> None:
        self._session_factory = session_factory or SessionLocal
        self._cfg = cfg or load_phase2_config()
        self._code_release = code_release

    def _next_data_revision(self, session: Session, session_date: date, watermark_hash: str) -> tuple[int, FeatureCalculationRun | None]:
        """Determine whether an identical completed run already exists (idempotent) or allocate next revision."""
        existing_runs = session.scalars(
            select(FeatureCalculationRun)
            .where(
                FeatureCalculationRun.session_date == session_date,
                FeatureCalculationRun.feature_set_version == self._cfg.version,
                FeatureCalculationRun.config_hash == self._cfg.config_hash,
            )
            .order_by(desc(FeatureCalculationRun.data_revision), desc(FeatureCalculationRun.created_at))
        ).all()
        if not existing_runs:
            return 1, None
        latest = existing_runs[0]
        latest_wm = json.loads(latest.source_watermarks_json or "{}")
        if latest.status == FeatureRunStatus.COMPLETED.value and latest_wm.get("watermark_hash") == watermark_hash:
            return latest.data_revision, latest
        return latest.data_revision + 1, None

    def run_for_session(
        self,
        session_date: date,
        *,
        run_type: str = FeatureRunType.DAILY_EOD.value,
        data_mode: str = "LIVE_OFFICIAL",
        force_new_revision: bool = False,
        parent_run_id: str | None = None,
        replay_reason: str | None = None,
        resume_run_id: str | None = None,
        include_intraday: bool = True,
        fail_after_batch: int | None = None,
        inject_error_symbol: str | None = None,
    ) -> dict[str, Any]:
        """Execute full deterministic Phase 2 calculation pipeline for `session_date`."""
        t0 = time.perf_counter()
        cfg = self._cfg

        # Validate exchange calendar — never fabricate a trading session on holidays/weekends!
        s_info = default_calendar.get_session_info(session_date)
        if not s_info.is_trading_day:
            return {
                "status": "NO_TRADING_SESSION",
                "session_date": session_date.isoformat(),
                "session_type": s_info.session_type,
                "message": f"{session_date.isoformat()} is a non-trading day ({s_info.session_type}); no feature snapshot created.",
            }

        # Stage 1 & 2: Sync feature registry, load point-in-time universe & batched Phase 1 inputs
        with self._session_factory() as s:
            sync_feature_registry(s, feature_set_version=cfg.version)
            members, snap_id_map = load_point_in_time_universe(s, session_date)
            valid_iids = [m["instrument_id"] for m in members if m.get("instrument_id")]
            p1 = load_batched_phase1_inputs(s, session_date=session_date, instrument_ids=valid_iids)
            prior_breadth = _build_prior_universe_breadth_map(
                s, session_date=session_date, feature_set_version=cfg.version
            )

            # Build deterministic input watermark across Phase 1 records
            stock_bar_hashes = [
                f"{iid}:{bars[-1]['trade_date'].isoformat()}:{bars[-1]['raw_record_hash']}:{len(bars)}"
                for iid, bars in sorted(p1["stock_bars_by_id"].items())
                if bars
            ]
            idx_bar_hashes = [
                f"{code}:{bars[-1]['trade_date'].isoformat()}:{bars[-1]['raw_record_hash']}:{len(bars)}"
                for code, bars in sorted(p1["index_bars_by_code"].items())
                if bars
            ]
            deliv_hashes = [
                f"{iid}:{recs[-1]['trade_date'].isoformat()}:{recs[-1]['raw_record_hash']}:{len(recs)}"
                for iid, recs in sorted(p1["delivery_by_id"].items())
                if recs
            ]
            watermarks = {
                "membership_snapshots": snap_id_map,
                "phase1_run_id": p1["phase1_run_id"],
                "stock_bars_digest": hashlib.sha256("|".join(stock_bar_hashes).encode()).hexdigest()[:16],
                "index_bars_digest": hashlib.sha256("|".join(idx_bar_hashes).encode()).hexdigest()[:16],
                "delivery_digest": hashlib.sha256("|".join(deliv_hashes).encode()).hexdigest()[:16],
                "stock_bar_rows": sum(len(v) for v in p1["stock_bars_by_id"].values()),
                "index_bar_rows": sum(len(v) for v in p1["index_bars_by_code"].values()),
                "delivery_rows": sum(len(v) for v in p1["delivery_by_id"].values()),
            }
            watermarks["watermark_hash"] = _compute_watermark_hash(watermarks)

            # Idempotency / resume handling
            if resume_run_id:
                run = s.get(FeatureCalculationRun, resume_run_id)
                if run is None:
                    raise ValueError(f"Feature calculation run {resume_run_id} not found for resume.")
                run.status = FeatureRunStatus.RUNNING.value
                data_revision = run.data_revision
                run_id = run.id
                s.commit()
            else:
                next_rev, identical_run = self._next_data_revision(s, session_date, watermarks["watermark_hash"])
                if identical_run is not None and not force_new_revision:
                    s.commit()
                    rep = self.get_run_report(identical_run.id)
                    rep["idempotent_reused"] = True
                    return rep

                data_revision = next_rev if not (identical_run and force_new_revision) else (identical_run.data_revision + 1)
                run = FeatureCalculationRun(
                    session_date=session_date,
                    run_type=run_type,
                    status=FeatureRunStatus.RUNNING.value,
                    feature_set_version=cfg.version,
                    config_hash=cfg.config_hash,
                    code_release=self._code_release,
                    data_revision=data_revision,
                    data_mode=data_mode,
                    source_watermarks_json=json.dumps(watermarks),
                    phase1_ingestion_run_id=p1["phase1_run_id"],
                    input_row_count=watermarks["stock_bar_rows"] + watermarks["index_bar_rows"] + watermarks["delivery_rows"],
                    expected_securities=len(members),
                    expected_indices=len(ALLOWED_INDICES),
                    parent_run_id=parent_run_id,
                    replay_reason=replay_reason,
                )
                s.add(run)
                s.commit()
                run_id = run.id

        # If universe is completely empty, mark PARTIAL / BLOCKED_UPSTREAM
        if not members:
            with self._session_factory() as s:
                r = s.get(FeatureCalculationRun, run_id)
                if r:
                    r.status = FeatureRunStatus.FAILED.value
                    r.finished_at = _utcnow()
                    r.duration_seconds = round(time.perf_counter() - t0, 3)
                    r.error_summary = "No active 10-index universe membership snapshot found (Phase 1 prerequisite missing)."
                    s.commit()
            return self.get_run_report(run_id)

        # Stage 3: Calculate all 10 Index Feature Series
        index_features: dict[str, dict[str, Any]] = {}
        for code in ALLOWED_INDICES:
            index_features[code] = compute_index_feature_bundle(
                code,
                p1["index_bars_by_code"].get(code, []),
                session_date=session_date,
                cfg=cfg,
            )

        nifty_feat = index_features["NIFTY_50"]
        nifty_rets = nifty_feat["returns"]
        nifty_closes_tail = nifty_feat.get("closes_tail") or []
        trading_dates_ref = nifty_feat.get("dates") or []

        # Compute RS vs Nifty 50 for each index (Nifty 50 itself = NOT_APPLICABLE!)
        nifty_5d_val = (nifty_rets.get("5d") or {}).get("value")
        for code in ALLOWED_INDICES:
            idx_f = index_features[code]
            if code == "NIFTY_50":
                idx_f["rs_vs_nifty_5d"] = None
                idx_f["rs_vs_nifty_status"] = FeatureStatus.NOT_APPLICABLE.value
            else:
                r5 = (idx_f["returns"].get("5d") or {}).get("value")
                if r5 is not None and nifty_5d_val is not None:
                    idx_f["rs_vs_nifty_5d"] = round(float(r5) - float(nifty_5d_val), 8)
                    idx_f["rs_vs_nifty_status"] = FeatureStatus.AVAILABLE.value
                else:
                    idx_f["rs_vs_nifty_5d"] = None
                    idx_f["rs_vs_nifty_status"] = FeatureStatus.SOURCE_MISSING.value

        # Stage 4 & 5: Validate stock series + compute base stock features (returns, MAs, momentum, breakouts, structure, volume, delivery)
        f_cfg = cfg.features
        fe_cfg = cfg.feature_engine
        pref_basis = fe_cfg["price_basis"]["preferred"]
        allow_raw = bool(fe_cfg["price_basis"]["allow_raw_when_no_unverified_action"])
        bk_cfg = f_cfg["breakout"]
        ps_cfg = f_cfg["price_structure"]
        vol_cfg = f_cfg["volume"]
        deliv_cfg = f_cfg["delivery"]
        bench_cfg = f_cfg["benchmark"]

        validated_by_key: dict[str, Any] = {}
        validated_bars_by_id: dict[str, list[dict[str, Any]]] = {}
        stock_features_by_key: dict[str, dict[str, Any]] = {}
        bench_res_by_key: dict[str, dict[str, Any]] = {}
        failed_sec_count = 0

        for m in members:
            skey = m["security_key"]
            iid = m.get("instrument_id")
            bench_res_by_key[skey] = resolve_primary_benchmark_p2(
                m,
                members,
                min_peers=int(bench_cfg.get("minimum_valid_peer_count", 3)),
                allow_parent_proxy=bool(bench_cfg.get("parent_index_proxy_allowed", True)),
            )
            if not iid:
                stock_features_by_key[skey] = {
                    "member": m,
                    "input_valid": False,
                    "overall_status": StockOutcomeStatus.BLOCKED_UPSTREAM.value,
                    "price_basis": "RAW_UNADJUSTED",
                    "adjustment_factor_version": None,
                    "history_sessions": 0,
                    "feature_coverage_pct": 0.0,
                    "statuses": {"instrument_resolution": FeatureStatus.BLOCKED_UPSTREAM.value},
                    "warnings": ["Unresolved canonical instrument in Phase 1 membership snapshot."],
                }
                continue

            vs = prepare_validated_price_series(
                p1["stock_bars_by_id"].get(iid, []),
                session_date=session_date,
                preferred_basis=pref_basis,
                allow_raw_when_no_unverified_action=allow_raw,
                is_index=False,
            )
            validated_by_key[skey] = vs
            if not vs.is_valid_for_session:
                o_status = (
                    StockOutcomeStatus.BLOCKED_UPSTREAM.value
                    if vs.input_status in {FeatureStatus.SOURCE_MISSING.value, FeatureStatus.SOURCE_STALE.value, FeatureStatus.SOURCE_NOT_FINAL.value}
                    else StockOutcomeStatus.INVALID_INPUT.value
                )
                stock_features_by_key[skey] = {
                    "member": m,
                    "input_valid": False,
                    "overall_status": o_status,
                    "price_basis": vs.price_basis,
                    "adjustment_factor_version": vs.adjustment_factor_version,
                    "history_sessions": len(vs.bars),
                    "feature_coverage_pct": 0.0,
                    "statuses": {"price_series": vs.input_status},
                    "warnings": vs.warnings,
                    "source_ids": vs.source_ids,
                }
                continue

            bars = vs.bars
            validated_bars_by_id[iid] = bars
            if not trading_dates_ref and len(bars) > len(trading_dates_ref):
                trading_dates_ref = [b["trade_date"] for b in bars]

            closes = [b["close"] for b in bars]
            ret_out = compute_returns_and_roc(
                bars,
                price_basis=vs.price_basis,
                horizons=tuple(f_cfg.get("returns_sessions", [1, 3, 5, 10, 20])),
                roc_horizons=tuple(f_cfg["roc"].get("periods", [5, 10, 20])),
            )
            ma_out = compute_moving_averages(
                closes,
                ema_periods=tuple(f_cfg.get("ema_periods", [9, 20, 50])),
                sma_period=int(f_cfg.get("sma_periods", [200])[0]),
                slope_sessions=tuple(f_cfg.get("ema_slope_sessions", [1, 3, 5])),
            )
            mom_out = compute_momentum_indicators(
                closes,
                rsi_period=int(f_cfg["rsi"].get("period", 14)),
                macd_fast=int(f_cfg["macd"].get("fast_period", 12)),
                macd_slow=int(f_cfg["macd"].get("slow_period", 26)),
                macd_signal=int(f_cfg["macd"].get("signal_period", 9)),
            )
            vol_out = compute_volume_features(
                bars,
                baseline_sessions=int(vol_cfg.get("baseline_sessions", 20)),
                long_context_sessions=int(vol_cfg.get("long_context_sessions", 60)),
            )
            bk_out = compute_breakout_features(
                bars,
                volume_ratio_20d_mean=vol_out["volume_ratio_20d_mean"],
                tick_size=float(m.get("tick_size") or 0.05),
                confirmation_buffer_pct=float(bk_cfg.get("confirmation_buffer_pct", 0.10)),
                near_level_max_distance_pct=float(bk_cfg.get("near_level_max_distance_pct", 2.0)),
                volume_ratio_min=float(bk_cfg.get("volume_ratio_min", 1.5)),
                required_sessions_for_252d=cfg.required_sessions_for_252d,
                range_sessions_min=int(bk_cfg.get("range_sessions_min", 5)),
                range_sessions_max=int(bk_cfg.get("range_sessions_max", 20)),
            )
            ps_out = compute_price_structure(
                bars,
                recent_window=int(ps_cfg.get("recent_window_sessions", 5)),
                previous_window=int(ps_cfg.get("previous_window_sessions", 5)),
                pivot_left=int(ps_cfg.get("pivot_left_sessions", 3)),
                pivot_right=int(ps_cfg.get("pivot_right_sessions", 3)),
            )
            deliv_out = compute_delivery_features(
                p1["delivery_by_id"].get(iid, []),
                session_date=session_date,
                baseline_sessions=int(deliv_cfg.get("baseline_sessions", 20)),
                long_context_sessions=int(deliv_cfg.get("long_context_sessions", 60)),
                near_median_relative_band=float(deliv_cfg.get("near_median_relative_band", 0.05)),
                min_prior_sessions=min(20, max(5, len(p1["delivery_by_id"].get(iid, [])) - 1)) if len(p1["delivery_by_id"].get(iid, [])) >= 21 else 20,
            )
            sr_out = compute_reference_levels(
                session_date=session_date,
                current_close=bars[-1]["close"],
                current_raw_close=bars[-1]["raw_close"],
                price_basis=vs.price_basis,
                breakout_features=bk_out,
                price_structure=ps_out,
                source_ids=vs.source_ids,
            )

            stock_features_by_key[skey] = {
                "member": m,
                "input_valid": True,
                "price_basis": vs.price_basis,
                "adjustment_factor_version": vs.adjustment_factor_version,
                "history_sessions": len(bars),
                "raw_close": bars[-1]["raw_close"],
                "adjusted_close": bars[-1]["close"],
                "last_open": bars[-1]["open"],
                "last_high": bars[-1]["high"],
                "last_low": bars[-1]["low"],
                "last_volume": bars[-1]["volume"],
                "closes_tail": closes[-6:],
                "returns": ret_out["returns"],
                "raw_returns": ret_out["raw_returns"],
                "roc": ret_out["roc"],
                "moving_averages": ma_out,
                "momentum": mom_out,
                "volume": vol_out,
                "breakout": bk_out,
                "price_structure": ps_out,
                "delivery": deliv_out,
                "reference_levels": sr_out,
                "source_ids": vs.source_ids,
                "warnings": list(vs.warnings) + list(deliv_out.get("warnings") or []),
            }

        # Stage 6: Peer Baskets (strictly excluding subject stock!) & Relative Strength
        peer_baskets_to_persist: dict[str, dict[str, Any]] = {}
        min_peers = int(bench_cfg.get("minimum_valid_peer_count", 3))

        for m in members:
            skey = m["security_key"]
            feat = stock_features_by_key[skey]
            bmap = bench_res_by_key[skey]
            if not feat.get("input_valid"):
                feat["benchmark"] = bmap
                feat["relative_strength"] = {}
                continue

            btype = bmap["benchmark_type"]
            bcode = bmap["benchmark_code"]
            bench_rets: dict[str, dict[str, Any]] | None = None
            bench_lvl_now: float | None = None
            bench_lvl_5d: float | None = None

            if btype in {BenchmarkType.SECTOR_INDEX.value, BenchmarkType.PARENT_INDEX_PROXY.value} and bcode in index_features:
                idx_b = index_features[bcode]
                bench_rets = idx_b["returns"]
                ct = idx_b.get("closes_tail") or []
                bench_lvl_now = ct[-1] if ct else None
                bench_lvl_5d = ct[-6] if len(ct) >= 6 else None
            elif btype == BenchmarkType.SYNTHETIC_INDUSTRY_PEERS.value:
                peer_ids = bmap["peer_security_ids"]
                peer_bars_map = {pid: validated_bars_by_id[pid] for pid in peer_ids if pid in validated_bars_by_id}
                pb = compute_compounded_peer_basket_returns(
                    peer_bars_by_id=peer_bars_map,
                    trading_dates=trading_dates_ref,
                    min_valid_peers=min_peers,
                    subject_security_id=m.get("instrument_id"),
                )
                bench_rets = pb["returns"]
                bench_lvl_now = pb["basket_index_level"]
                bench_lvl_5d = pb["basket_index_level_5d_ago"]
                bmap["peer_count"] = pb["valid_member_count"]

                # Compute peer participation (% of valid peers above rising 20 EMA, excluding subject!)
                p_valid_ma = 0
                p_abv_r20 = 0
                p_abv_50 = 0
                for pid in peer_ids:
                    pf = stock_features_by_key.get(pid)
                    if pf and pf.get("input_valid"):
                        pma = pf.get("moving_averages") or {}
                        if pma.get("close_above_ema20") is not None:
                            p_valid_ma += 1
                            if pma["close_above_ema20"] and pma.get("ema20_rising_5d") is True:
                                p_abv_r20 += 1
                        if pma.get("close_above_ema50") is True:
                            p_abv_50 += 1
                pct_p_r20 = round(p_abv_r20 / float(p_valid_ma), 6) if p_valid_ma > 0 else None
                pct_p_50 = round(p_abv_50 / float(p_valid_ma), 6) if p_valid_ma > 0 else None
                bmap["pct_peers_above_rising_ema20"] = pct_p_r20

                # Persist subject-excluding peer basket snapshot
                bkey_persist = f"{bcode}:EXCL:{m['symbol']}"
                peer_baskets_to_persist[bkey_persist] = {
                    "basket_key": bkey_persist,
                    "industry_key": bmap["industry_key"],
                    "industry_display": m.get("industry") or bmap["industry_key"],
                    "excluded_security_id": m.get("instrument_id"),
                    "member_security_ids": sorted(peer_bars_map.keys()),
                    "valid_member_count": pb["valid_member_count"],
                    "returns": pb["returns"],
                    "pct_peers_above_rising_ema20": pct_p_r20,
                    "basket_above_rising_ema20": (pct_p_r20 >= 0.50) if pct_p_r20 is not None else None,
                    "basket_above_ema50": (pct_p_50 >= 0.50) if pct_p_50 is not None else None,
                }

            rs_out = compute_relative_strength(
                stock_returns=feat["returns"],
                stock_closes_tail=feat["closes_tail"],
                nifty_returns=nifty_rets,
                nifty_closes_tail=nifty_closes_tail,
                benchmark_returns=bench_rets,
                benchmark_level_now=bench_lvl_now,
                benchmark_level_5d_ago=bench_lvl_5d,
                is_nifty50_self=False,
            )
            feat["benchmark"] = bmap
            feat["benchmark_returns"] = bench_rets or {}
            feat["relative_strength"] = rs_out

            # Combine all field-level statuses & compute feature_coverage_pct (excluding NOT_APPLICABLE)
            all_st = {
                **(feat.get("returns_statuses") or {}),
                **{f"return_{k}": v["status"] for k, v in feat["returns"].items()},
                **feat["moving_averages"]["statuses"],
                **feat["momentum"]["statuses"],
                **feat["volume"]["statuses"],
                **feat["breakout"]["statuses"],
                **feat["price_structure"]["statuses"],
                **feat["delivery"]["statuses"],
                **rs_out["statuses"],
            }
            feat["statuses"] = all_st
            applicable = [v for v in all_st.values() if v != FeatureStatus.NOT_APPLICABLE.value]
            avail_cnt = sum(1 for v in applicable if v == FeatureStatus.AVAILABLE.value)
            feat["feature_coverage_pct"] = round((avail_cnt / float(len(applicable))) * 100.0, 2) if applicable else 0.0

            if feat["feature_coverage_pct"] >= 99.9:
                feat["overall_status"] = StockOutcomeStatus.COMPLETE.value
            elif feat["history_sessions"] < 200:
                feat["overall_status"] = StockOutcomeStatus.INSUFFICIENT_HISTORY.value
            else:
                feat["overall_status"] = StockOutcomeStatus.PARTIAL_FEATURES.value

        # Stage 7: Selected-Universe & Per-Index Breadth + Deterministic Market Regime
        breadth_all = compute_all_breadth_snapshots(
            universe_members=members,
            stock_features_by_key=stock_features_by_key,
            min_coverage_pct=float(cfg.market_breadth.get("minimum_coverage_pct", 90.0)),
            ad_precision=float(cfg.market_breadth.get("advancing_declining_precision", 1e-8)),
            prior_universe_pct_above_ema20=prior_breadth,
        )
        regime_out = classify_market_regime(
            index_features_by_code=index_features,
            universe_breadth=breadth_all["selected_universe"],
            index_breadth_by_code=breadth_all["by_index"],
            regime_config=cfg.market_regime,
            breadth_config=cfg.market_breadth,
            feature_set_version=cfg.version,
            config_hash=cfg.config_hash,
        )

        # Stage 8: Bounded Intraday Observations (only for POTENTIAL_BREAKOUT_ONLY candidates)
        intraday_snapshots: list[dict[str, Any]] = []
        if include_intraday and bool(fe_cfg.get("intraday", {}).get("enabled", True)):
            intra_scope = str(fe_cfg["intraday"].get("scope", "POTENTIAL_BREAKOUT_ONLY"))
            cand_iids = [
                m["instrument_id"]
                for m in members
                if m.get("instrument_id")
                and stock_features_by_key[m["security_key"]].get("input_valid")
                and stock_features_by_key[m["security_key"]]["breakout"]["breakout_state"]
                in {
                    BreakoutState.APPROACHING_LEVEL.value,
                    BreakoutState.INTRADAY_PENETRATION_ONLY.value,
                    BreakoutState.CLOSE_ABOVE_LEVEL_UNCONFIRMED_VOLUME.value,
                    BreakoutState.CONFIRMED_DAILY_BREAKOUT.value,
                }
            ]
            with self._session_factory() as s:
                intra_bars_map = load_batched_intraday_bars(s, instrument_ids=cand_iids, session_date=session_date)

            as_of_eod_ist = datetime(session_date.year, session_date.month, session_date.day, 15, 30, tzinfo=IST)
            for m in members:
                skey = m["security_key"]
                iid = m.get("instrument_id")
                feat = stock_features_by_key[skey]
                bk_st = (feat.get("breakout") or {}).get("breakout_state", BreakoutState.DATA_INCOMPLETE.value)
                by_d = intra_bars_map.get(iid, {}) if iid else {}
                obs = compute_intraday_observations(
                    session_date=session_date,
                    as_of_timestamp_ist=as_of_eod_ist,
                    breakout_state=bk_st,
                    current_session_bars=by_d.get(session_date),
                    prior_session_bars_by_date={d: bs for d, bs in by_d.items() if d < session_date},
                    scope=intra_scope,
                    interval_minutes=int(fe_cfg["intraday"].get("interval_minutes", 15)),
                )
                intraday_snapshots.append({
                    "member": m,
                    "snapshot_timestamp": as_of_eod_ist.astimezone(timezone.utc),
                    "obs": obs,
                })

        # Stage 9: Persist in bounded checkpointed transactions (Index, Breadth, Regime, Peer Baskets, Stock Batches)
        index_id_by_code = p1["index_id_by_code"]
        with self._session_factory() as s:
            # Deactivate older active snapshots for same session+version ONLY when committing new revision cleanly
            if not resume_run_id:
                s.execute(
                    update(IndexDailyFeatureSnapshot)
                    .where(
                        IndexDailyFeatureSnapshot.session_date == session_date,
                        IndexDailyFeatureSnapshot.feature_set_version == cfg.version,
                        IndexDailyFeatureSnapshot.data_revision < data_revision,
                    )
                    .values(is_active=False)
                )
                s.execute(
                    update(MarketBreadthSnapshot)
                    .where(
                        MarketBreadthSnapshot.session_date == session_date,
                        MarketBreadthSnapshot.feature_set_version == cfg.version,
                        MarketBreadthSnapshot.data_revision < data_revision,
                    )
                    .values(is_active=False)
                )
                s.execute(
                    update(MarketRegimeSnapshot)
                    .where(
                        MarketRegimeSnapshot.session_date == session_date,
                        MarketRegimeSnapshot.feature_set_version == cfg.version,
                        MarketRegimeSnapshot.data_revision < data_revision,
                    )
                    .values(is_active=False)
                )
                s.execute(
                    update(PeerBasketSnapshot)
                    .where(
                        PeerBasketSnapshot.session_date == session_date,
                        PeerBasketSnapshot.feature_set_version == cfg.version,
                        PeerBasketSnapshot.data_revision < data_revision,
                    )
                    .values(is_active=False)
                )

            # Check whether market/index stage was already checkpointed on a resumed run
            mkt_ckpt = s.scalar(
                select(FeatureRunCheckpoint).where(
                    FeatureRunCheckpoint.run_id == run_id,
                    FeatureRunCheckpoint.stage == "MARKET_AND_INDICES",
                    FeatureRunCheckpoint.partition_key == "all",
                    FeatureRunCheckpoint.status == "COMPLETED",
                )
            )
            if mkt_ckpt is None:
                for code in ALLOWED_INDICES:
                    ix = index_features[code]
                    ma = ix.get("moving_averages") or {}
                    refs = (ix.get("breakout") or {}).get("references") or {}
                    s.add(
                        IndexDailyFeatureSnapshot(
                            calculation_run_id=run_id,
                            index_id=index_id_by_code.get(code),
                            index_code=code,
                            display_name=ix["display_name"],
                            index_kind=ix["index_kind"],
                            session_date=session_date,
                            feature_set_version=cfg.version,
                            data_revision=data_revision,
                            is_active=True,
                            price_basis=ix["price_basis"],
                            history_sessions=ix["history_sessions"],
                            close=_dec(ix.get("close"), 4),
                            return_1d=_dec((ix["returns"].get("1d") or {}).get("value")),
                            return_3d=_dec((ix["returns"].get("3d") or {}).get("value")),
                            return_5d=_dec((ix["returns"].get("5d") or {}).get("value")),
                            return_10d=_dec((ix["returns"].get("10d") or {}).get("value")),
                            return_20d=_dec((ix["returns"].get("20d") or {}).get("value")),
                            ema_9=_dec(ma.get("ema_9"), 6),
                            ema_20=_dec(ma.get("ema_20"), 6),
                            ema_50=_dec(ma.get("ema_50"), 6),
                            sma_200=_dec(ma.get("sma_200"), 6),
                            ema20_slope_1=_dec(ma.get("ema20_slope_1")),
                            ema20_slope_3=_dec(ma.get("ema20_slope_3")),
                            ema20_slope_5=_dec(ma.get("ema20_slope_5")),
                            ema20_rising_5d=ma.get("ema20_rising_5d"),
                            close_above_ema20=ma.get("close_above_ema20"),
                            close_above_ema50=ma.get("close_above_ema50"),
                            close_above_sma200=ma.get("close_above_sma200"),
                            ema20_above_ema50=ma.get("ema20_above_ema50"),
                            reclaimed_ema20=ma.get("reclaimed_ema20"),
                            prior_20d_high=_dec((refs.get("prior_20d") or {}).get("high"), 4),
                            prior_20d_low=_dec((refs.get("prior_20d") or {}).get("low"), 4),
                            prior_50d_high=_dec((refs.get("prior_50d") or {}).get("high"), 4),
                            prior_50d_low=_dec((refs.get("prior_50d") or {}).get("low"), 4),
                            prior_252d_high=_dec((refs.get("prior_252d") or {}).get("high"), 4),
                            prior_252d_low=_dec((refs.get("prior_252d") or {}).get("low"), 4),
                            rs_vs_nifty_5d=_dec(ix.get("rs_vs_nifty_5d")),
                            rs_vs_nifty_status=ix.get("rs_vs_nifty_status", FeatureStatus.AVAILABLE.value),
                            overall_status=ix["overall_status"],
                            feature_coverage_pct=ix["feature_coverage_pct"],
                            feature_status_map_json=json.dumps(ix["statuses"]),
                            quality_warnings_json=json.dumps(ix["warnings"]),
                        )
                    )

                for b_item in [breadth_all["selected_universe"], *breadth_all["by_index"].values()]:
                    s.add(
                        MarketBreadthSnapshot(
                            calculation_run_id=run_id,
                            scope=b_item["scope"],
                            index_code=b_item["index_code"],
                            index_code_key=b_item["index_code_key"],
                            session_date=session_date,
                            feature_set_version=cfg.version,
                            data_revision=data_revision,
                            is_active=True,
                            expected_constituent_count=b_item["expected_constituent_count"],
                            valid_constituent_count=b_item["valid_constituent_count"],
                            excluded_or_missing_count=b_item["excluded_or_missing_count"],
                            coverage_pct=b_item["coverage_pct"],
                            breadth_status=b_item["breadth_status"],
                            advances=b_item["advances"],
                            declines=b_item["declines"],
                            unchanged=b_item["unchanged"],
                            advance_decline_ratio=_dec(b_item["advance_decline_ratio"], 6),
                            ad_ratio_status=b_item["ad_ratio_status"],
                            above_ema20_count=b_item["above_ema20_count"],
                            pct_above_ema20=_dec(b_item["pct_above_ema20"], 6),
                            above_rising_ema20_count=b_item["above_rising_ema20_count"],
                            pct_above_rising_ema20=_dec(b_item["pct_above_rising_ema20"], 6),
                            above_ema50_count=b_item["above_ema50_count"],
                            pct_above_ema50=_dec(b_item["pct_above_ema50"], 6),
                            new_20d_high_close_count=b_item["new_20d_high_close_count"],
                            new_20d_low_close_count=b_item["new_20d_low_close_count"],
                            new_52w_high_close_count=b_item["new_52w_high_close_count"],
                            new_52w_low_close_count=b_item["new_52w_low_close_count"],
                            new_52w_eligible_count=b_item["new_52w_eligible_count"],
                            equal_weight_return_1d=_dec(b_item["equal_weight_return_1d"]),
                            equal_weight_return_3d=_dec(b_item["equal_weight_return_3d"]),
                            equal_weight_return_5d=_dec(b_item["equal_weight_return_5d"]),
                            breadth_change_1d_pp=_dec(b_item["breadth_change_1d_pp"], 6),
                            breadth_change_3d_pp=_dec(b_item["breadth_change_3d_pp"], 6),
                            breadth_change_5d_pp=_dec(b_item["breadth_change_5d_pp"], 6),
                        )
                    )

                s.add(
                    MarketRegimeSnapshot(
                        calculation_run_id=run_id,
                        session_date=session_date,
                        feature_set_version=cfg.version,
                        config_hash=cfg.config_hash,
                        data_revision=data_revision,
                        is_active=True,
                        regime=regime_out["regime"],
                        boolean_tests_json=json.dumps(regime_out["boolean_tests"]),
                        input_values_json=json.dumps(regime_out["input_values"]),
                        missing_inputs_json=json.dumps(regime_out["missing_inputs"]),
                        evidence_text=regime_out["evidence_text"],
                        market_insight_json=json.dumps(regime_out["market_insight"]),
                    )
                )

                for pb_item in peer_baskets_to_persist.values():
                    pr = pb_item["returns"]
                    s.add(
                        PeerBasketSnapshot(
                            calculation_run_id=run_id,
                            basket_key=pb_item["basket_key"],
                            industry_key=pb_item["industry_key"],
                            industry_display=pb_item["industry_display"],
                            excluded_security_id=pb_item["excluded_security_id"],
                            session_date=session_date,
                            feature_set_version=cfg.version,
                            data_revision=data_revision,
                            is_active=True,
                            member_security_ids_json=json.dumps(pb_item["member_security_ids"]),
                            valid_member_count=pb_item["valid_member_count"],
                            return_1d=_dec((pr.get("1d") or {}).get("value")),
                            return_3d=_dec((pr.get("3d") or {}).get("value")),
                            return_5d=_dec((pr.get("5d") or {}).get("value")),
                            return_10d=_dec((pr.get("10d") or {}).get("value")),
                            return_20d=_dec((pr.get("20d") or {}).get("value")),
                            pct_peers_above_rising_ema20=_dec(pb_item["pct_peers_above_rising_ema20"], 6),
                            basket_above_rising_ema20=pb_item["basket_above_rising_ema20"],
                            basket_above_ema50=pb_item["basket_above_ema50"],
                            status_map_json=json.dumps({k: v["status"] for k, v in pr.items()}),
                            source_watermark_json=json.dumps({"watermark_hash": watermarks["watermark_hash"]}),
                        )
                    )

                s.add(
                    FeatureRunCheckpoint(
                        run_id=run_id,
                        stage="MARKET_AND_INDICES",
                        partition_key="all",
                        status="COMPLETED",
                        processed_count=len(ALLOWED_INDICES),
                        attempt_count=1,
                    )
                )
                s.commit()

        # Persist stock snapshots in bounded checkpointed batches!
        batch_size = max(10, cfg.batch_size)
        for batch_idx, start_i in enumerate(range(0, len(members), batch_size)):
            part_key = f"stock_batch_{batch_idx:03d}"
            batch = members[start_i : start_i + batch_size]

            with self._session_factory() as s:
                done_ckpt = s.scalar(
                    select(FeatureRunCheckpoint).where(
                        FeatureRunCheckpoint.run_id == run_id,
                        FeatureRunCheckpoint.stage == "STOCK_FEATURES",
                        FeatureRunCheckpoint.partition_key == part_key,
                        FeatureRunCheckpoint.status == "COMPLETED",
                    )
                )
                if done_ckpt is not None:
                    continue  # Already committed prior to worker crash -> idempotent resume!

                # Fault injection hook for worker-crash recovery tests!
                if fail_after_batch is not None and batch_idx == fail_after_batch:
                    r = s.get(FeatureCalculationRun, run_id)
                    if r:
                        r.status = FeatureRunStatus.PARTIAL.value
                        r.error_summary = f"Simulated worker interruption at {part_key}."
                        s.commit()
                    raise RuntimeError(f"Simulated worker interruption at {part_key}")

                # Deactivate older revision rows for this batch
                batch_keys = [m["security_key"] for m in batch]
                if not resume_run_id:
                    s.execute(
                        update(StockDailyFeatureSnapshot)
                        .where(
                            StockDailyFeatureSnapshot.security_key.in_(batch_keys),
                            StockDailyFeatureSnapshot.session_date == session_date,
                            StockDailyFeatureSnapshot.feature_set_version == cfg.version,
                            StockDailyFeatureSnapshot.data_revision < data_revision,
                        )
                        .values(is_active=False)
                    )
                    s.execute(
                        update(SupportResistanceReferenceLevel)
                        .where(
                            SupportResistanceReferenceLevel.security_key.in_(batch_keys),
                            SupportResistanceReferenceLevel.session_date == session_date,
                            SupportResistanceReferenceLevel.feature_set_version == cfg.version,
                            SupportResistanceReferenceLevel.data_revision < data_revision,
                        )
                        .values(is_active=False)
                    )

                for m in batch:
                    skey = m["security_key"]
                    try:
                        if inject_error_symbol and m["symbol"] == inject_error_symbol:
                            raise RuntimeError(f"Injected isolated calculation failure for {m['symbol']}")
                        feat = stock_features_by_key[skey]
                        bmap = feat.get("benchmark") or bench_res_by_key[skey]
                        ma = feat.get("moving_averages") or {}
                        mom = feat.get("momentum") or {}
                        vol = feat.get("volume") or {}
                        bk = feat.get("breakout") or {}
                        refs = bk.get("references") or {}
                        ps = feat.get("price_structure") or {}
                        deliv = feat.get("delivery") or {}
                        rs = feat.get("relative_strength") or {}
                        rets = feat.get("returns") or {}
                        roc = feat.get("roc") or {}
                        n_ex = rs.get("nifty_excess") or {}
                        b_ex = rs.get("benchmark_excess") or {}
                        b_rets = feat.get("benchmark_returns") or {}

                        s.add(
                            StockDailyFeatureSnapshot(
                                calculation_run_id=run_id,
                                security_id=m.get("instrument_id"),
                                security_key=skey,
                                symbol=m["symbol"],
                                exchange=m.get("exchange", "NSE"),
                                series=m.get("series", "EQ"),
                                isin=m.get("isin"),
                                index_memberships_json=json.dumps(m.get("memberships") or []),
                                industry=m.get("industry"),
                                session_date=session_date,
                                feature_set_version=cfg.version,
                                data_revision=data_revision,
                                is_active=True,
                                price_basis=feat.get("price_basis", "RAW_UNADJUSTED"),
                                adjustment_factor_version=feat.get("adjustment_factor_version"),
                                source_watermark_json=json.dumps({
                                    "watermark_hash": watermarks["watermark_hash"],
                                    "source_ids": feat.get("source_ids", []),
                                }),
                                history_sessions=int(feat.get("history_sessions") or 0),
                                raw_close=_dec(feat.get("raw_close"), 4),
                                adjusted_close=_dec(feat.get("adjusted_close"), 4),
                                last_open=_dec(feat.get("last_open"), 4),
                                last_high=_dec(feat.get("last_high"), 4),
                                last_low=_dec(feat.get("last_low"), 4),
                                last_volume=feat.get("last_volume"),
                                tick_size=_dec(m.get("tick_size", 0.05), 4),
                                return_1d=_dec((rets.get("1d") or {}).get("value")),
                                return_3d=_dec((rets.get("3d") or {}).get("value")),
                                return_5d=_dec((rets.get("5d") or {}).get("value")),
                                return_10d=_dec((rets.get("10d") or {}).get("value")),
                                return_20d=_dec((rets.get("20d") or {}).get("value")),
                                raw_returns_json=json.dumps(feat.get("raw_returns") or {}),
                                rsi_14=_dec(mom.get("rsi_14"), 6),
                                macd_line=_dec(mom.get("macd_line"), 6),
                                macd_signal=_dec(mom.get("macd_signal"), 6),
                                macd_histogram=_dec(mom.get("macd_histogram"), 6),
                                roc_5=_dec((roc.get("roc_5") or {}).get("value")),
                                roc_10=_dec((roc.get("roc_10") or {}).get("value")),
                                roc_20=_dec((roc.get("roc_20") or {}).get("value")),
                                obv=vol.get("obv"),
                                obv_slope_5d=_dec(vol.get("obv_slope_5d"), 4),
                                obv_direction_5d=vol.get("obv_direction_5d"),
                                ema_9=_dec(ma.get("ema_9"), 6),
                                ema_20=_dec(ma.get("ema_20"), 6),
                                ema_50=_dec(ma.get("ema_50"), 6),
                                sma_200=_dec(ma.get("sma_200"), 6),
                                ema20_slope_1=_dec(ma.get("ema20_slope_1")),
                                ema20_slope_3=_dec(ma.get("ema20_slope_3")),
                                ema20_slope_5=_dec(ma.get("ema20_slope_5")),
                                ema50_slope_5=_dec(ma.get("ema50_slope_5")),
                                ema20_rising_5d=ma.get("ema20_rising_5d"),
                                close_above_ema9=ma.get("close_above_ema9"),
                                close_above_ema20=ma.get("close_above_ema20"),
                                close_above_ema50=ma.get("close_above_ema50"),
                                close_above_sma200=ma.get("close_above_sma200"),
                                ema9_above_ema20=ma.get("ema9_above_ema20"),
                                ema20_above_ema50=ma.get("ema20_above_ema50"),
                                ema50_above_sma200=ma.get("ema50_above_sma200"),
                                benchmark_type=bmap["benchmark_type"],
                                benchmark_code=bmap.get("benchmark_code"),
                                benchmark_peer_count=bmap.get("peer_count"),
                                benchmark_resolution_reason=bmap.get("resolution_reason", ""),
                                benchmark_is_proxy=bool(bmap.get("is_proxy")),
                                rs_excess_nifty_1d=_dec((n_ex.get("1d") or {}).get("value")),
                                rs_excess_nifty_3d=_dec((n_ex.get("3d") or {}).get("value")),
                                rs_excess_nifty_5d=_dec((n_ex.get("5d") or {}).get("value")),
                                rs_excess_nifty_10d=_dec((n_ex.get("10d") or {}).get("value")),
                                rs_excess_nifty_20d=_dec((n_ex.get("20d") or {}).get("value")),
                                rs_ratio_nifty=_dec(rs.get("rs_ratio_nifty")),
                                rs_ratio_nifty_change_5d=_dec(rs.get("rs_ratio_nifty_change_5d")),
                                rs_ratio_nifty_slope_5d=_dec(rs.get("rs_ratio_nifty_slope_5d")),
                                benchmark_return_5d=_dec((b_rets.get("5d") or {}).get("value")),
                                rs_excess_benchmark_1d=_dec((b_ex.get("1d") or {}).get("value")),
                                rs_excess_benchmark_3d=_dec((b_ex.get("3d") or {}).get("value")),
                                rs_excess_benchmark_5d=_dec((b_ex.get("5d") or {}).get("value")),
                                rs_excess_benchmark_10d=_dec((b_ex.get("10d") or {}).get("value")),
                                rs_excess_benchmark_20d=_dec((b_ex.get("20d") or {}).get("value")),
                                rs_ratio_benchmark=_dec(rs.get("rs_ratio_benchmark")),
                                rs_ratio_benchmark_change_5d=_dec(rs.get("rs_ratio_benchmark_change_5d")),
                                benchmark_returns_json=json.dumps({
                                    k: v.get("value") for k, v in b_rets.items()
                                }),
                                price_structure_state=ps.get("state", "INSUFFICIENT_HISTORY"),
                                higher_high=ps.get("higher_high"),
                                higher_low=ps.get("higher_low"),
                                price_structure_json=json.dumps({
                                    "recent_window": ps.get("recent_window"),
                                    "previous_window": ps.get("previous_window"),
                                    "confirmed_swing_high": ps.get("confirmed_swing_high"),
                                    "confirmed_swing_low": ps.get("confirmed_swing_low"),
                                }),
                                breakout_type=bk.get("breakout_type"),
                                breakout_state=bk.get("breakout_state", BreakoutState.DATA_INCOMPLETE.value),
                                breakout_reference_level=_dec(bk.get("reference_level"), 4),
                                breakout_distance_pct=_dec(bk.get("distance_pct"), 6),
                                prior_20d_high=_dec((refs.get("prior_20d") or {}).get("high"), 4),
                                prior_50d_high=_dec((refs.get("prior_50d") or {}).get("high"), 4),
                                prior_252d_high=_dec((refs.get("prior_252d") or {}).get("high"), 4),
                                prior_20d_low=_dec((refs.get("prior_20d") or {}).get("low"), 4),
                                prior_50d_low=_dec((refs.get("prior_50d") or {}).get("low"), 4),
                                prior_252d_low=_dec((refs.get("prior_252d") or {}).get("low"), 4),
                                failed_breakout_active=bool((bk.get("failed_breakout") or {}).get("failed")),
                                breakout_details_json=json.dumps({
                                    "qualifying_breakouts": bk.get("qualifying_breakouts") or [],
                                    "consolidation_range": bk.get("consolidation_range") or {},
                                    "failed_breakout": bk.get("failed_breakout") or {},
                                    "intraday_penetration": bk.get("intraday_penetration", False),
                                    "daily_close_confirmed": bk.get("daily_close_confirmed", False),
                                }),
                                prior_20d_vol_mean=_dec(vol.get("prior_20d_vol_mean"), 4),
                                prior_20d_vol_median=_dec(vol.get("prior_20d_vol_median"), 4),
                                prior_60d_vol_mean=_dec(vol.get("prior_60d_vol_mean"), 4),
                                volume_ratio_20d_mean=_dec(vol.get("volume_ratio_20d_mean"), 6),
                                volume_ratio_20d_median=_dec(vol.get("volume_ratio_20d_median"), 6),
                                volume_band=vol.get("volume_band", "UNKNOWN"),
                                median_traded_value_20d_inr=_dec(vol.get("median_traded_value_20d_inr"), 2),
                                close_location=_dec(vol.get("close_location"), 6),
                                delivery_pct=_dec(deliv.get("delivery_pct"), 4),
                                delivery_pct_calculated=_dec(deliv.get("delivery_pct_calculated"), 4),
                                delivery_prior_20d_median_pct=_dec(deliv.get("prior_20d_median_pct"), 4),
                                delivery_prior_60d_median_pct=_dec(deliv.get("prior_60d_median_pct"), 4),
                                delivery_ratio_20d=_dec(deliv.get("delivery_ratio_20d"), 6),
                                delivery_delta_20d_pp=_dec(deliv.get("delivery_delta_20d_pp"), 4),
                                delivery_qty_ratio_20d=_dec(deliv.get("delivery_qty_ratio_20d"), 6),
                                delivery_state=deliv.get("delivery_state", DeliveryState.MISSING_OFFICIAL_DELIVERY.value),
                                delivery_details_json=json.dumps({
                                    "deliverable_quantity": deliv.get("deliverable_quantity"),
                                    "total_traded_quantity": deliv.get("total_traded_quantity"),
                                    "published_delivery_pct": deliv.get("delivery_pct_published"),
                                    "prior_sessions_used": deliv.get("prior_sessions_used", 0),
                                    "source_id": deliv.get("source_id"),
                                }),
                                overall_status=feat.get("overall_status", StockOutcomeStatus.INVALID_INPUT.value),
                                feature_coverage_pct=float(feat.get("feature_coverage_pct") or 0.0),
                                feature_status_map_json=json.dumps(feat.get("statuses") or {}),
                                quality_warnings_json=json.dumps(feat.get("warnings") or []),
                            )
                        )

                        # Persist normalized Support/Resistance reference levels
                        sr_levels = (feat.get("reference_levels") or {}).get("levels") or []
                        for lv in sr_levels:
                            s.add(
                                SupportResistanceReferenceLevel(
                                    calculation_run_id=run_id,
                                    security_id=m.get("instrument_id"),
                                    security_key=skey,
                                    symbol=m["symbol"],
                                    session_date=session_date,
                                    feature_set_version=cfg.version,
                                    data_revision=data_revision,
                                    is_active=True,
                                    level_type=lv["level_type"],
                                    raw_price=_dec(lv.get("raw_price"), 4),
                                    adjusted_price=_dec(lv.get("adjusted_price"), 4),
                                    source_window=lv["source_window"],
                                    reference_date=date.fromisoformat(lv["reference_date"]) if lv.get("reference_date") else None,
                                    known_from_session=date.fromisoformat(lv["known_from_session"]) if lv.get("known_from_session") else None,
                                    calculation_method=lv["calculation_method"],
                                    formula_version=lv["formula_version"],
                                    price_basis=lv["price_basis"],
                                    source_ids_json=json.dumps(lv.get("source_ids") or []),
                                    distance_inr=_dec(lv.get("distance_inr"), 4),
                                    distance_pct=_dec(lv.get("distance_pct"), 6),
                                    role=lv["role"],
                                    status=lv["status"],
                                )
                            )

                        # Persist Feature Quality Ledger entry (summary per stock)
                        missing_f = [k for k, v in (feat.get("statuses") or {}).items() if v != FeatureStatus.AVAILABLE.value]
                        s.add(
                            FeatureQualityLedger(
                                calculation_run_id=run_id,
                                security_id=m.get("instrument_id"),
                                security_key=skey,
                                symbol=m["symbol"],
                                session_date=session_date,
                                feature_group="ALL_DAILY_FEATURES",
                                required_input_count=len(feat.get("statuses") or {}),
                                available_input_count=len(feat.get("statuses") or {}) - len(missing_f),
                                status=feat.get("overall_status", StockOutcomeStatus.INVALID_INPUT.value),
                                missing_fields_json=json.dumps(missing_f[:50]),
                                warmup_limitation=(
                                    "INSUFFICIENT_HISTORY_252"
                                    if (feat.get("statuses") or {}).get("prior_252d_high") == FeatureStatus.INSUFFICIENT_HISTORY_252.value
                                    else None
                                ),
                                action_adjustment_warning=(
                                    "ACTION_ADJUSTMENT_UNVERIFIED"
                                    if feat.get("price_basis") == "ACTION_ADJUSTMENT_UNVERIFIED"
                                    else None
                                ),
                            )
                        )
                    except Exception as exc:
                        failed_sec_count += 1
                        logger.warning("Isolated Phase 2 stock feature failure for %s: %s", m["symbol"], exc)
                        s.add(
                            StockDailyFeatureSnapshot(
                                calculation_run_id=run_id,
                                security_id=m.get("instrument_id"),
                                security_key=skey,
                                symbol=m["symbol"],
                                exchange=m.get("exchange", "NSE"),
                                series=m.get("series", "EQ"),
                                isin=m.get("isin"),
                                index_memberships_json=json.dumps(m.get("memberships") or []),
                                industry=m.get("industry"),
                                session_date=session_date,
                                feature_set_version=cfg.version,
                                data_revision=data_revision,
                                is_active=True,
                                overall_status=StockOutcomeStatus.INVALID_INPUT.value,
                                feature_coverage_pct=0.0,
                                feature_status_map_json=json.dumps({"calculation_error": FeatureStatus.INVALID_INPUT.value}),
                                quality_warnings_json=json.dumps([f"Isolated calculation error: {exc}"]),
                            )
                        )
                        s.add(
                            FeatureQualityLedger(
                                calculation_run_id=run_id,
                                security_id=m.get("instrument_id"),
                                security_key=skey,
                                symbol=m["symbol"],
                                session_date=session_date,
                                feature_group="ALL_DAILY_FEATURES",
                                status=StockOutcomeStatus.INVALID_INPUT.value,
                                calculation_error=str(exc),
                            )
                        )

                s.add(
                    FeatureRunCheckpoint(
                        run_id=run_id,
                        stage="STOCK_FEATURES",
                        partition_key=part_key,
                        status="COMPLETED",
                        processed_count=len(batch),
                        attempt_count=1,
                    )
                )
                s.commit()

        # Persist intraday observations
        if intraday_snapshots:
            with self._session_factory() as s:
                intra_ckpt = s.scalar(
                    select(FeatureRunCheckpoint).where(
                        FeatureRunCheckpoint.run_id == run_id,
                        FeatureRunCheckpoint.stage == "INTRADAY_OBSERVATIONS",
                        FeatureRunCheckpoint.partition_key == "all",
                        FeatureRunCheckpoint.status == "COMPLETED",
                    )
                )
                if intra_ckpt is None:
                    for item in intraday_snapshots:
                        m = item["member"]
                        obs = item["obs"]
                        exists_i = s.scalar(
                            select(StockIntradayFeatureSnapshot.id).where(
                                StockIntradayFeatureSnapshot.security_key == m["security_key"],
                                StockIntradayFeatureSnapshot.session_date == session_date,
                                StockIntradayFeatureSnapshot.snapshot_timestamp == item["snapshot_timestamp"],
                                StockIntradayFeatureSnapshot.interval == "15m",
                                StockIntradayFeatureSnapshot.feature_set_version == cfg.version,
                            )
                        )
                        if exists_i is not None:
                            continue
                        s.add(
                            StockIntradayFeatureSnapshot(
                                calculation_run_id=run_id,
                                security_id=m.get("instrument_id"),
                                security_key=m["security_key"],
                                symbol=m["symbol"],
                                session_date=session_date,
                                snapshot_timestamp=item["snapshot_timestamp"],
                                interval="15m",
                                feature_set_version=cfg.version,
                                data_status=obs["data_status"],
                                vwap_value=_dec(obs.get("vwap_value"), 4),
                                vwap_method=obs["vwap_method"],
                                last_bar_close=_dec(obs.get("last_bar_close"), 4),
                                close_above_vwap=obs.get("close_above_vwap"),
                                distance_from_vwap_pct=_dec(obs.get("distance_from_vwap_pct"), 6),
                                orb_status=obs["orb_status"],
                                orb_high=_dec(obs.get("orb_high"), 4),
                                orb_low=_dec(obs.get("orb_low"), 4),
                                orb_midpoint=_dec(obs.get("orb_midpoint"), 4),
                                close_above_orb_high=obs.get("close_above_orb_high"),
                                tod_bucket=obs.get("tod_bucket"),
                                tod_bucket_volume=obs.get("tod_bucket_volume"),
                                tod_baseline_mean_volume=_dec(obs.get("tod_baseline_mean_volume"), 4),
                                tod_baseline_sessions=int(obs.get("tod_baseline_sessions") or 0),
                                intraday_rvol_bucket=_dec(obs.get("intraday_rvol_bucket"), 6),
                                source_bar_ids_json=json.dumps(obs.get("source_bar_ids") or []),
                                quality_notes_json=json.dumps(obs.get("quality_notes") or []),
                            )
                        )
                    s.add(
                        FeatureRunCheckpoint(
                            run_id=run_id,
                            stage="INTRADAY_OBSERVATIONS",
                            partition_key="all",
                            status="COMPLETED",
                            processed_count=len(intraday_snapshots),
                            attempt_count=1,
                        )
                    )
                    s.commit()

        # Stage 10: Validate row counts, compute coverage breakdown & finalize run status
        elapsed = round(time.perf_counter() - t0, 3)
        with self._session_factory() as s:
            snaps = s.scalars(
                select(StockDailyFeatureSnapshot).where(StockDailyFeatureSnapshot.calculation_run_id == run_id)
            ).all()
            idx_cnt = int(
                s.scalar(
                    select(func.count(IndexDailyFeatureSnapshot.id)).where(
                        IndexDailyFeatureSnapshot.calculation_run_id == run_id
                    )
                )
                or 0
            )
            processed = len(snaps)
            complete_n = sum(1 for x in snaps if x.overall_status == StockOutcomeStatus.COMPLETE.value)
            incomplete_n = processed - complete_n

            def _pct(count: int) -> float:
                return round((count / float(processed)) * 100.0, 2) if processed else 0.0

            coverage_summary = {
                "expected_universe_members": len(members),
                "processed_universe_members": processed,
                "stock_daily_price_coverage_pct": _pct(sum(1 for x in snaps if x.adjusted_close is not None)),
                "index_daily_history_processed": idx_cnt,
                "returns_5d_coverage_pct": _pct(sum(1 for x in snaps if x.return_5d is not None)),
                "ema20_coverage_pct": _pct(sum(1 for x in snaps if x.ema_20 is not None)),
                "sma200_coverage_pct": _pct(sum(1 for x in snaps if x.sma_200 is not None)),
                "prior_252d_coverage_pct": _pct(sum(1 for x in snaps if x.prior_252d_high is not None)),
                "benchmark_resolved_pct": _pct(sum(1 for x in snaps if x.benchmark_type != BenchmarkType.NONE.value)),
                "benchmark_type_counts": {
                    bt.value: sum(1 for x in snaps if x.benchmark_type == bt.value) for bt in BenchmarkType
                },
                "rs_nifty_5d_coverage_pct": _pct(sum(1 for x in snaps if x.rs_excess_nifty_5d is not None)),
                "volume_ratio_20d_coverage_pct": _pct(sum(1 for x in snaps if x.volume_ratio_20d_mean is not None)),
                "delivery_coverage_pct": _pct(sum(1 for x in snaps if x.delivery_ratio_20d is not None)),
                "status_counts": {
                    st.value: sum(1 for x in snaps if x.overall_status == st.value) for st in StockOutcomeStatus
                },
                "market_regime": regime_out["regime"],
                "breadth_coverage_pct": breadth_all["selected_universe"]["coverage_pct"],
            }

            alerts: list[str] = []
            if processed != len(members):
                alerts.append(f"Row count mismatch: processed={processed} vs expected={len(members)}")
            if breadth_all["selected_universe"]["coverage_pct"] < float(cfg.market_breadth.get("minimum_coverage_pct", 90.0)):
                alerts.append(f"Breadth coverage below minimum threshold: {breadth_all['selected_universe']['coverage_pct']}%")
            if failed_sec_count > 0:
                alerts.append(f"{failed_sec_count} securities encountered isolated calculation errors.")

            # NEVER mark PARTIAL/incomplete run as COMPLETED when rows are missing or failed
            if processed == len(members) and idx_cnt == len(ALLOWED_INDICES) and failed_sec_count == 0:
                final_status = FeatureRunStatus.COMPLETED.value
            else:
                final_status = FeatureRunStatus.PARTIAL.value

            run_rec = s.get(FeatureCalculationRun, run_id)
            if run_rec:
                run_rec.status = final_status
                run_rec.processed_securities = processed
                run_rec.complete_securities = complete_n
                run_rec.incomplete_securities = incomplete_n
                run_rec.failed_securities = failed_sec_count
                run_rec.processed_indices = idx_cnt
                run_rec.coverage_summary_json = json.dumps(coverage_summary)
                run_rec.alerts_json = json.dumps(alerts)
                run_rec.metrics_json = json.dumps({
                    "feature_calculation_duration_seconds": elapsed,
                    "feature_securities_expected_total": len(members),
                    "feature_securities_processed_total": processed,
                    "feature_securities_incomplete_total": incomplete_n,
                    "feature_securities_failed_total": failed_sec_count,
                    "peer_benchmark_resolution_total": coverage_summary["benchmark_type_counts"],
                    "worker_count": cfg.max_workers,
                    "batch_size": batch_size,
                })
                run_rec.finished_at = _utcnow()
                run_rec.duration_seconds = elapsed
                s.commit()

        return self.get_run_report(run_id)

    def replay_from_correction(
        self,
        earliest_changed_session: date,
        latest_session: date,
        *,
        replay_reason: str = "SOURCE_DATA_CORRECTION",
        data_mode: str = "LIVE_OFFICIAL",
    ) -> list[dict[str, Any]]:
        """Replay all trading sessions from earliest changed session through latest_session."""
        sessions = default_calendar.get_trading_days(earliest_changed_session, latest_session)
        results: list[dict[str, Any]] = []
        for td in sessions:
            results.append(
                self.run_for_session(
                    td,
                    run_type=FeatureRunType.CORRECTION_REPLAY.value,
                    data_mode=data_mode,
                    force_new_revision=True,
                    replay_reason=replay_reason,
                )
            )
        return results

    def submit_background_replay(
        self,
        session_date: date,
        *,
        replay_reason: str = "ADMIN_MANUAL_REPLAY",
    ) -> dict[str, Any]:
        """Submit asynchronous replay so HTTP handler never blocks on full-universe calculation."""
        fut = _P2_BG_EXECUTOR.submit(
            self.run_for_session,
            session_date,
            run_type=FeatureRunType.HISTORICAL_REPLAY.value,
            force_new_revision=True,
            replay_reason=replay_reason,
        )
        return {
            "status": "QUEUED",
            "session_date": session_date.isoformat(),
            "replay_reason": replay_reason,
            "feature_set_version": self._cfg.version,
            "submitted": not fut.done() or True,
        }

    def get_run_report(self, run_id: str) -> dict[str, Any]:
        with self._session_factory() as s:
            r = s.get(FeatureCalculationRun, run_id)
            if r is None:
                raise ValueError(f"Feature calculation run {run_id} not found.")
            return {
                "calculation_run_id": r.id,
                "as_of_session": r.session_date.isoformat(),
                "run_type": r.run_type,
                "status": r.status,
                "feature_set_version": r.feature_set_version,
                "config_hash": r.config_hash,
                "code_release": r.code_release,
                "data_revision": r.data_revision,
                "data_mode": r.data_mode,
                "phase1_ingestion_run_id": r.phase1_ingestion_run_id,
                "source_watermarks": json.loads(r.source_watermarks_json or "{}"),
                "expected_securities": r.expected_securities,
                "processed_securities": r.processed_securities,
                "complete_securities": r.complete_securities,
                "incomplete_securities": r.incomplete_securities,
                "failed_securities": r.failed_securities,
                "expected_indices": r.expected_indices,
                "processed_indices": r.processed_indices,
                "coverage": json.loads(r.coverage_summary_json or "{}"),
                "alerts": json.loads(r.alerts_json or "[]"),
                "metrics": json.loads(r.metrics_json or "{}"),
                "error_summary": r.error_summary,
                "parent_run_id": r.parent_run_id,
                "replay_reason": r.replay_reason,
                "started_at": r.started_at.isoformat(),
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
                "duration_seconds": r.duration_seconds,
            }
