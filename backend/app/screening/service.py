"""Phase 3 Full-Universe Daily Screening & Ranking Orchestrator (Section 16).

Guarantees:
- Consumes immutable Phase 1 & Phase 2 snapshots (never recalculates Phase 2 indicators!).
- Evaluates EVERY unique current constituent of all ten configured Nifty indices.
- Percentiles computed across the FULL valid point-in-time universe (including rejected stocks!).
- Enforces completeness invariant: run marked `COMPLETED` ONLY when
  `terminal_result_count == expected_security_count`.
- Batched O(1) SQL reads (zero N+1 queries) and checkpointed batch commits.
- Per-security exception isolation -> creates a `DATA_INCOMPLETE` terminal row on error.
- Idempotent replay & revision lineage (`supersedes_run_id`) preserving prior audited runs.
- Worker crash/restart resumes from last committed batch checkpoint without duplicating rows.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import desc, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.market_features.contracts import BenchmarkType, FeatureRunStatus
from app.market_features.data_access import load_point_in_time_universe
from app.market_features.models import (
    FeatureCalculationRun,
    IndexDailyFeatureSnapshot,
    MarketBreadthSnapshot,
    MarketRegimeSnapshot,
    PeerBasketSnapshot,
    StockDailyFeatureSnapshot,
    SupportResistanceReferenceLevel,
)
from app.screening.config import Phase3Config, load_phase3_config
from app.screening.contracts import OutcomeStatus, ReasonSeverity, ScreeningRunStatus, ScoreStatus, make_reason
from app.screening.hard_gates import evaluate_hard_gates
from app.screening.models import (
    ScreeningModelRegistry,
    ScreeningRankSnapshot,
    ScreeningRun,
    ScreeningRunCheckpoint,
    StockScreeningReason,
    StockScreeningResult,
    StockScreeningScoreComponent,
)
from app.screening.ranking import assign_comparable_ranks, classify_outcome_and_explain
from app.screening.scoring import (
    compute_average_rank_percentiles,
    compute_market_score,
    compute_preliminary_structural_risk,
    compute_stock_score_ledger,
)
from app.screening.setup_filters import evaluate_setup_filters
from app.services.nse_swing.calendar_service import default_calendar
from app.services.nse_swing.config_loader import ALLOWED_INDICES
from app.services.nse_swing.models import (
    NseSwingCorporateEvent,
    NseSwingDerivativesDaily,
    NseSwingSurveillanceDaily,
)
from app.storage.database import SessionLocal

logger = logging.getLogger("market_lab.screening")
_P3_BG_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="p3_screening")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _f(val: Decimal | float | None) -> float | None:
    return float(val) if val is not None else None


def _ensure_model_registered(session: Session, cfg: Phase3Config, effective_date: date) -> None:
    exists = session.scalar(
        select(ScreeningModelRegistry.id).where(
            ScreeningModelRegistry.model_version == cfg.version,
            ScreeningModelRegistry.config_hash == cfg.config_hash,
        )
    )
    if exists is None:
        session.add(
            ScreeningModelRegistry(
                model_version=cfg.version,
                model_name=cfg.model_name,
                config_hash=cfg.config_hash,
                config_json=json.dumps(cfg.raw, sort_keys=True, default=str),
                effective_from_session=effective_date,
                change_summary="Registered Phase 3 screening configuration.",
                is_active=True,
            )
        )
        session.flush()


class ScreeningOrchestratorService:
    """Orchestrates full-universe Phase 3 daily screening runs, replays, and coverage reporting."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker | None = None,
        cfg: Phase3Config | None = None,
        batch_size: int = 100,
    ) -> None:
        self._session_factory = session_factory or SessionLocal
        self._cfg = cfg or load_phase3_config()
        self._batch_size = max(10, batch_size)

    def run_screening_for_session(
        self,
        scan_session: date,
        *,
        phase2_run_id: str | None = None,
        quotes_by_security_key: dict[str, dict[str, Any]] | None = None,
        phase4_inputs_by_security_key: dict[str, dict[str, Any]] | None = None,
        phase4_clearance_by_security_key: dict[str, dict[str, Any]] | None = None,
        delivery_applicable_by_key: dict[str, bool] | None = None,
        force_new: bool = False,
        replay_reason: str | None = None,
        resume_run_id: str | None = None,
        fail_after_batch: int | None = None,
        inject_error_symbol: str | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Execute deterministic Phase 3 full-universe screening over persisted Phase 1 & Phase 2 snapshots."""
        t0 = time.perf_counter()
        cfg = self._cfg
        ref_now = now_utc or _utcnow()

        # Verify NSE trading session
        s_info = default_calendar.get_session_info(scan_session)
        if not s_info.is_trading_day:
            return {
                "status": "NOT_EVALUATED",
                "scan_session": scan_session.isoformat(),
                "session_type": s_info.session_type,
                "message": f"{scan_session.isoformat()} is a non-trading day ({s_info.session_type}); screening not run.",
            }

        # Stage 1–5: Load Phase 2 run, point-in-time universe, and ALL persisted snapshots in O(1) batched SQL queries
        with self._session_factory() as s:
            _ensure_model_registered(s, cfg, scan_session)
            members, snap_id_map = load_point_in_time_universe(s, scan_session)
            if not members:
                raise ValueError(f"No point-in-time 10-index universe snapshot available for {scan_session.isoformat()}.")

            # Resolve Phase 2 run for this session
            if phase2_run_id:
                p2_run = s.get(FeatureCalculationRun, phase2_run_id)
            else:
                p2_run = s.scalar(
                    select(FeatureCalculationRun)
                    .where(
                        FeatureCalculationRun.session_date == scan_session,
                        FeatureCalculationRun.status.in_([FeatureRunStatus.COMPLETED.value, FeatureRunStatus.PARTIAL.value]),
                    )
                    .order_by(desc(FeatureCalculationRun.data_revision), desc(FeatureCalculationRun.created_at))
                    .limit(1)
                )
            if p2_run is None:
                raise ValueError(f"No Phase 2 feature calculation run found for {scan_session.isoformat()}. Run Phase 2 first.")

            # Freeze immutable input snapshot bundle ID
            p4_digest = (
                hashlib.sha256(
                    json.dumps(
                        {
                            "inputs": phase4_inputs_by_security_key,
                            "clearance": phase4_clearance_by_security_key,
                        },
                        sort_keys=True,
                        default=str,
                    ).encode()
                ).hexdigest()[:16]
                if phase4_inputs_by_security_key is not None
                else None
            )
            bundle_raw = json.dumps({
                "scan_session": scan_session.isoformat(),
                "phase1_run_id": p2_run.phase1_ingestion_run_id,
                "phase2_run_id": p2_run.id,
                "p2_watermarks": p2_run.source_watermarks_json,
                "membership_snapshots": snap_id_map,
                "has_phase4": phase4_inputs_by_security_key is not None,
                "phase4_digest": p4_digest,
            }, sort_keys=True)
            bundle_id = hashlib.sha256(bundle_raw.encode()).hexdigest()[:24]

            # Idempotency check & supersedes_run_id resolution
            prev_latest = s.scalar(
                select(ScreeningRun)
                .where(
                    ScreeningRun.scan_session == scan_session,
                    ScreeningRun.is_latest_for_session.is_(True),
                )
                .order_by(desc(ScreeningRun.created_at))
                .limit(1)
            )
            if (
                not resume_run_id
                and not force_new
                and prev_latest is not None
                and prev_latest.status == ScreeningRunStatus.COMPLETED.value
                and prev_latest.input_snapshot_bundle_id == bundle_id
                and prev_latest.model_version == cfg.version
                and prev_latest.config_hash == cfg.config_hash
            ):
                s.commit()
                rep = self.get_run_summary(prev_latest.id)
                rep["idempotent_reused"] = True
                return rep

            if resume_run_id:
                run = s.get(ScreeningRun, resume_run_id)
                if run is None:
                    raise ValueError(f"Screening run {resume_run_id} not found for resume.")
                run.status = ScreeningRunStatus.RUNNING.value
                run_id = run.id
                s.commit()
            else:
                run = ScreeningRun(
                    scan_session=scan_session,
                    status=ScreeningRunStatus.RUNNING.value,
                    expected_security_count=len(members),
                    input_snapshot_bundle_id=bundle_id,
                    phase1_run_id=p2_run.phase1_ingestion_run_id,
                    phase2_run_id=p2_run.id,
                    model_version=cfg.version,
                    config_hash=cfg.config_hash,
                    data_mode=p2_run.data_mode,
                    supersedes_run_id=prev_latest.id if prev_latest else None,
                    replay_reason=replay_reason,
                    is_latest_for_session=False,  # Published ONLY after commit & completion check!
                )
                s.add(run)
                s.commit()
                run_id = run.id

            # Load ALL Phase 2 snapshots in O(1) batched queries (ZERO N+1!)
            stock_snaps_rows = s.scalars(
                select(StockDailyFeatureSnapshot).where(StockDailyFeatureSnapshot.calculation_run_id == p2_run.id)
            ).all()
            index_snaps_rows = s.scalars(
                select(IndexDailyFeatureSnapshot).where(IndexDailyFeatureSnapshot.calculation_run_id == p2_run.id)
            ).all()
            breadth_rows = s.scalars(
                select(MarketBreadthSnapshot).where(MarketBreadthSnapshot.calculation_run_id == p2_run.id)
            ).all()
            regime_row = s.scalar(
                select(MarketRegimeSnapshot).where(MarketRegimeSnapshot.calculation_run_id == p2_run.id).limit(1)
            )
            peer_rows = s.scalars(
                select(PeerBasketSnapshot).where(PeerBasketSnapshot.calculation_run_id == p2_run.id)
            ).all()
            sr_rows = s.scalars(
                select(SupportResistanceReferenceLevel).where(SupportResistanceReferenceLevel.calculation_run_id == p2_run.id)
            ).all()

            # Load Phase 1 surveillance, derivatives, corporate events in batched IN queries
            valid_iids = [m["instrument_id"] for m in members if m.get("instrument_id")]
            surv_map: dict[str, dict[str, Any]] = {}
            deriv_map: dict[str, dict[str, Any]] = {}
            events_map: dict[str, list[dict[str, Any]]] = {}

            for i in range(0, len(valid_iids), 400):
                chunk = valid_iids[i : i + 400]
                for r in s.scalars(
                    select(NseSwingSurveillanceDaily)
                    .where(
                        NseSwingSurveillanceDaily.instrument_id.in_(chunk),
                        NseSwingSurveillanceDaily.trade_date <= scan_session,
                    )
                    .order_by(NseSwingSurveillanceDaily.trade_date.asc())
                ).all():
                    surv_map[r.instrument_id] = {
                        "band_pct": r.band_pct,
                        "asm_stage": r.asm_stage,
                        "gsm_stage": r.gsm_stage,
                        "esm_flag": r.esm_flag,
                        "trade_to_trade": r.trade_to_trade,
                        "periodic_call_auction": r.periodic_call_auction,
                        "suspended": r.suspended,
                        "remarks": r.remarks,
                    }
                for r in s.scalars(
                    select(NseSwingDerivativesDaily)
                    .where(
                        NseSwingDerivativesDaily.instrument_id.in_(chunk),
                        NseSwingDerivativesDaily.trade_date <= scan_session,
                    )
                    .order_by(NseSwingDerivativesDaily.trade_date.asc())
                ).all():
                    deriv_map[r.instrument_id] = {
                        "fno_applicable": r.fno_applicable,
                        "ban_flag": r.ban_flag,
                        "futures_oi": r.futures_oi,
                        "oi_change": r.oi_change,
                        "futures_basis_pct": r.futures_basis_pct,
                    }
                for ev in s.scalars(
                    select(NseSwingCorporateEvent).where(NseSwingCorporateEvent.instrument_id.in_(chunk))
                ).all():
                    events_map.setdefault(ev.instrument_id, []).append({
                        "event_type": ev.event_type,
                        "title": ev.title,
                        "sentiment": ev.sentiment,
                        "materiality": ev.materiality,
                        "event_date": ev.event_date.isoformat() if ev.event_date else None,
                    })

        # Convert ORM rows into pure dicts for deterministic in-memory screening
        feature_by_key: dict[str, dict[str, Any]] = {}
        for r in stock_snaps_rows:
            feature_by_key[r.security_key] = {
                "snapshot_id": r.id,
                "security_id": r.security_id,
                "security_key": r.security_key,
                "symbol": r.symbol,
                "as_of_session": r.session_date.isoformat(),
                "feature_set_version": r.feature_set_version,
                "price_basis": r.price_basis,
                "history_sessions": r.history_sessions,
                "raw_close": _f(r.raw_close),
                "adjusted_close": _f(r.adjusted_close),
                "tick_size": _f(r.tick_size),
                "return_1d": _f(r.return_1d),
                "return_3d": _f(r.return_3d),
                "return_5d": _f(r.return_5d),
                "return_10d": _f(r.return_10d),
                "return_20d": _f(r.return_20d),
                "ema_9": _f(r.ema_9),
                "ema_20": _f(r.ema_20),
                "ema_50": _f(r.ema_50),
                "sma_200": _f(r.sma_200),
                "ema20_slope_5": _f(r.ema20_slope_5),
                "ema50_slope_5": _f(r.ema50_slope_5),
                "ema20_rising_5d": r.ema20_rising_5d,
                "close_above_ema20": r.close_above_ema20,
                "close_above_ema50": r.close_above_ema50,
                "benchmark_type": r.benchmark_type,
                "benchmark_code": r.benchmark_code,
                "benchmark_peer_count": r.benchmark_peer_count,
                "benchmark_resolution_reason": r.benchmark_resolution_reason,
                "benchmark_is_proxy": r.benchmark_is_proxy,
                "rs_excess_nifty_3d": _f(r.rs_excess_nifty_3d),
                "rs_excess_nifty_5d": _f(r.rs_excess_nifty_5d),
                "rs_excess_nifty_10d": _f(r.rs_excess_nifty_10d),
                "rs_excess_benchmark_5d": _f(r.rs_excess_benchmark_5d),
                "benchmark_return_5d": _f(r.benchmark_return_5d),
                "price_structure_state": r.price_structure_state,
                "higher_high": r.higher_high,
                "higher_low": r.higher_low,
                "breakout_type": r.breakout_type,
                "breakout_state": r.breakout_state,
                "breakout_reference_level": _f(r.breakout_reference_level),
                "breakout_distance_pct": _f(r.breakout_distance_pct),
                "failed_breakout_active": r.failed_breakout_active,
                "volume_ratio_20d_mean": _f(r.volume_ratio_20d_mean),
                "median_traded_value_20d_inr": _f(r.median_traded_value_20d_inr),
                "close_location": _f(r.close_location),
                "obv_direction_5d": r.obv_direction_5d,
                "delivery_pct": _f(r.delivery_pct),
                "delivery_prior_20d_median_pct": _f(r.delivery_prior_20d_median_pct),
                "delivery_ratio_20d": _f(r.delivery_ratio_20d),
                "delivery_state": r.delivery_state,
                "overall_status": r.overall_status,
                "field_statuses": json.loads(r.feature_status_map_json or "{}"),
            }

        sr_by_key: dict[str, list[dict[str, Any]]] = {}
        for lv in sr_rows:
            sr_by_key.setdefault(lv.security_key, []).append({
                "level_type": lv.level_type,
                "adjusted_price": _f(lv.adjusted_price),
                "raw_price": _f(lv.raw_price),
                "source_window": lv.source_window,
                "reference_date": lv.reference_date.isoformat() if lv.reference_date else None,
                "known_from_session": lv.known_from_session.isoformat() if lv.known_from_session else None,
            })

        index_snaps: dict[str, dict[str, Any]] = {}
        for ix in index_snaps_rows:
            index_snaps[ix.index_code] = {
                "snapshot_id": ix.id,
                "index_code": ix.index_code,
                "display_name": ix.display_name,
                "index_kind": ix.index_kind,
                "return_5d": _f(ix.return_5d),
                "rs_vs_nifty_5d": _f(ix.rs_vs_nifty_5d),
                "close_above_ema20": ix.close_above_ema20,
                "ema20_rising_5d": ix.ema20_rising_5d,
                "close_above_ema50": ix.close_above_ema50,
            }

        universe_breadth: dict[str, Any] | None = None
        index_breadth_by_code: dict[str, dict[str, Any]] = {}
        for b in breadth_rows:
            bd = {
                "snapshot_id": b.id,
                "scope": b.scope,
                "index_code": b.index_code,
                "expected_constituent_count": b.expected_constituent_count,
                "valid_constituent_count": b.valid_constituent_count,
                "coverage_pct": b.coverage_pct,
                "breadth_status": b.breadth_status,
                "advance_decline_ratio": _f(b.advance_decline_ratio),
                "ad_ratio_status": b.ad_ratio_status,
                "pct_above_ema20": _f(b.pct_above_ema20),
                "pct_above_rising_ema20": _f(b.pct_above_rising_ema20),
                "pct_above_ema50": _f(b.pct_above_ema50),
            }
            if b.scope == "SELECTED_UNIVERSE":
                universe_breadth = bd
            elif b.index_code:
                index_breadth_by_code[b.index_code] = bd

        regime_dict = (
            {
                "snapshot_id": regime_row.id,
                "regime": regime_row.regime,
                "evidence_text": regime_row.evidence_text,
            }
            if regime_row
            else None
        )

        # Build benchmark info map (official indices + subject-excluding peer baskets)
        nifty_5d = (index_snaps.get("NIFTY_50") or {}).get("return_5d")
        benchmark_info_by_key: dict[str, dict[str, Any]] = {}
        for code, ix in index_snaps.items():
            ib = index_breadth_by_code.get(code) or {}
            benchmark_info_by_key[code] = {
                "benchmark_code": code,
                "benchmark_type": "SECTOR_INDEX" if ix["index_kind"] == "SECTOR" else "PARENT_INDEX_PROXY",
                "display_name": ix["display_name"],
                "return_5d": ix["return_5d"],
                "rs_vs_nifty_5d": ix["rs_vs_nifty_5d"],
                "above_rising_ema20": (ix["close_above_ema20"] is True and ix["ema20_rising_5d"] is True),
                "above_ema50": ix["close_above_ema50"],
                "pct_peers_above_rising_ema20": ib.get("pct_above_rising_ema20"),
            }

        peer_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for pb in peer_rows:
            r5 = _f(pb.return_5d)
            rs_n5 = round(r5 - nifty_5d, 8) if (r5 is not None and nifty_5d is not None) else None
            base_code = pb.basket_key.split(":EXCL:")[0]
            entry = {
                "benchmark_code": pb.basket_key,
                "base_benchmark_code": base_code,
                "benchmark_type": BenchmarkType.SYNTHETIC_INDUSTRY_PEERS.value,
                "display_name": f"Peer Basket: {pb.industry_display}",
                "industry_display": pb.industry_display,
                "return_5d": r5,
                "rs_vs_nifty_5d": rs_n5,
                "above_rising_ema20": pb.basket_above_rising_ema20,
                "above_ema50": pb.basket_above_ema50,
                "pct_peers_above_rising_ema20": _f(pb.pct_peers_above_rising_ema20),
                "valid_member_count": pb.valid_member_count,
            }
            benchmark_info_by_key[pb.basket_key] = entry
            peer_groups[base_code].append(entry)

        peer_summary_by_base: dict[str, dict[str, Any]] = {}
        for base_code, items in peer_groups.items():
            r5_vals = [x["return_5d"] for x in items if x["return_5d"] is not None]
            rs_vals = [x["rs_vs_nifty_5d"] for x in items if x["rs_vs_nifty_5d"] is not None]
            p20_vals = [x["pct_peers_above_rising_ema20"] for x in items if x["pct_peers_above_rising_ema20"] is not None]
            abv20_vals = [x["above_rising_ema20"] for x in items if x["above_rising_ema20"] is not None]
            abv50_vals = [x["above_ema50"] for x in items if x["above_ema50"] is not None]
            peer_summary_by_base[base_code] = {
                "benchmark_code": base_code,
                "benchmark_type": BenchmarkType.SYNTHETIC_INDUSTRY_PEERS.value,
                "display_name": items[0]["display_name"],
                "return_5d": round(sum(r5_vals) / len(r5_vals), 8) if r5_vals else None,
                "rs_vs_nifty_5d": round(sum(rs_vals) / len(rs_vals), 8) if rs_vals else None,
                "above_rising_ema20": (sum(1 for v in abv20_vals if v) >= (len(abv20_vals) / 2)) if abv20_vals else None,
                "above_ema50": (sum(1 for v in abv50_vals if v) >= (len(abv50_vals) / 2)) if abv50_vals else None,
                "pct_peers_above_rising_ema20": round(sum(p20_vals) / len(p20_vals), 6) if p20_vals else None,
                "valid_member_count": max((x["valid_member_count"] or 0) for x in items),
                "subject_excluding_variant_count": len(items),
            }

        # Stage 7 & 8: Evaluate Market Score ONCE + Full-Universe Percentile Populations (including valid rejected!)
        market_score_bundle = compute_market_score(
            market_regime_snap=regime_dict,
            universe_breadth_snap=universe_breadth,
            index_snaps_by_code=index_snaps,
            cfg=cfg,
        )

        # Full-universe percentiles across ALL valid point-in-time union constituents!
        rs_nifty_pop = {
            m["security_key"]: (
                Decimal(str(feature_by_key[m["security_key"]]["rs_excess_nifty_5d"]))
                if m["security_key"] in feature_by_key and feature_by_key[m["security_key"]].get("rs_excess_nifty_5d") is not None
                else None
            )
            for m in members
        }
        rs_bench_pop = {
            m["security_key"]: (
                Decimal(str(feature_by_key[m["security_key"]]["rs_excess_benchmark_5d"]))
                if m["security_key"] in feature_by_key and feature_by_key[m["security_key"]].get("rs_excess_benchmark_5d") is not None
                else None
            )
            for m in members
        }
        # Benchmark percentile population across distinct official sector indices + distinct synthetic industry peer baskets
        # (prevents large industries from over-weighting quartiles while preserving subject-excluding purity!)
        base_bench_rs_pop: dict[str, Decimal | None] = {}
        for bkey, binfo in benchmark_info_by_key.items():
            if binfo["benchmark_type"] == "SECTOR_INDEX":
                base_bench_rs_pop[bkey] = (
                    Decimal(str(binfo["rs_vs_nifty_5d"])) if binfo.get("rs_vs_nifty_5d") is not None else None
                )
        for base_code, psum in peer_summary_by_base.items():
            base_bench_rs_pop[base_code] = (
                Decimal(str(psum["rs_vs_nifty_5d"])) if psum.get("rs_vs_nifty_5d") is not None else None
            )

        bench_pct_res = compute_average_rank_percentiles(base_bench_rs_pop)
        # Compute subject-excluding percentile for each :EXCL:<SYMBOL> basket against the distinct benchmark set
        for bkey, binfo in benchmark_info_by_key.items():
            if binfo["benchmark_type"] == BenchmarkType.SYNTHETIC_INDUSTRY_PEERS.value and binfo.get("rs_vs_nifty_5d") is not None:
                subj_val = Decimal(str(binfo["rs_vs_nifty_5d"]))
                base_code = binfo["base_benchmark_code"]
                other_vals = [v for k, v in base_bench_rs_pop.items() if k != base_code and v is not None]
                all_vals = other_vals + [subj_val]
                n_b = len(all_vals)
                if n_b == 1:
                    bench_pct_res["percentiles"][bkey] = Decimal("1")
                else:
                    lt = sum(1 for v in all_vals if v < subj_val)
                    eq = sum(1 for v in all_vals if v == subj_val)
                    avg_r = Decimal(lt) + Decimal(eq - 1) / Decimal(2)
                    bench_pct_res["percentiles"][bkey] = (avg_r / Decimal(n_b - 1)).quantize(Decimal("0.000001"))

        universe_percentiles = {
            "rs_nifty_5d": compute_average_rank_percentiles(rs_nifty_pop),
            "rs_bench_5d": compute_average_rank_percentiles(rs_bench_pop),
            "benchmark_rs_5d": bench_pct_res,
        }

        # Stage 9–12: Evaluate EVERY unique security (isolated error handling -> DATA_INCOMPLETE row)
        evaluated: list[dict[str, Any]] = []
        isolated_errors = 0

        for m in members:
            skey = m["security_key"]
            iid = m.get("instrument_id")
            f_snap = feature_by_key.get(skey)
            try:
                if inject_error_symbol and m["symbol"] == inject_error_symbol:
                    raise RuntimeError(f"Injected isolated screening error for {m['symbol']}")

                bcode = (f_snap or {}).get("benchmark_code")
                btype = (f_snap or {}).get("benchmark_type")
                lookup_bkey = f"{bcode}:EXCL:{m['symbol']}" if btype == BenchmarkType.SYNTHETIC_INDUSTRY_PEERS.value else bcode
                b_info = benchmark_info_by_key.get(lookup_bkey) if lookup_bkey else None

                hg_res = evaluate_hard_gates(
                    member=m,
                    feature_snap=f_snap,
                    scan_session=scan_session,
                    cfg=cfg,
                    surveillance=surv_map.get(iid) if iid else None,
                    derivatives=deriv_map.get(iid) if iid else None,
                    corporate_events=events_map.get(iid) if iid else None,
                    quote=(quotes_by_security_key or {}).get(skey) or (quotes_by_security_key or {}).get(m["symbol"]),
                    phase4_clearance=(phase4_clearance_by_security_key or {}).get(skey) or (phase4_clearance_by_security_key or {}).get(m["symbol"]),
                    now_utc=ref_now,
                )
                sf_res = evaluate_setup_filters(
                    feature_snap=f_snap,
                    market_regime_snap=regime_dict,
                    benchmark_info=b_info,
                    scan_session=scan_session,
                    cfg=cfg,
                )
                prelim_risk = compute_preliminary_structural_risk(
                    feature_snap=f_snap,
                    reference_levels=sr_by_key.get(skey, []),
                    cfg=cfg,
                )
                deliv_app = True
                if delivery_applicable_by_key and skey in delivery_applicable_by_key:
                    deliv_app = bool(delivery_applicable_by_key[skey])
                elif delivery_applicable_by_key and m["symbol"] in delivery_applicable_by_key:
                    deliv_app = bool(delivery_applicable_by_key[m["symbol"]])

                p4_in = None
                if phase4_inputs_by_security_key:
                    p4_in = phase4_inputs_by_security_key.get(skey) or phase4_inputs_by_security_key.get(m["symbol"])

                # Map benchmark lookup key for percentile lookup
                score_f_snap = dict(f_snap) if f_snap else None
                if score_f_snap is not None and lookup_bkey:
                    score_f_snap["benchmark_code"] = lookup_bkey

                score_res = compute_stock_score_ledger(
                    security_key=skey,
                    feature_snap=score_f_snap,
                    market_score_bundle=market_score_bundle,
                    benchmark_info=b_info,
                    universe_percentiles=universe_percentiles,
                    spread_pct=hg_res["spread_pct"],
                    spread_status=hg_res["spread_status"],
                    preliminary_risk=prelim_risk,
                    cfg=cfg,
                    scan_session_iso=scan_session.isoformat(),
                    delivery_applicable=deliv_app,
                    phase4_inputs=p4_in,
                )
                outcome_res = classify_outcome_and_explain(
                    symbol=m["symbol"],
                    hard_gate_res=hg_res,
                    setup_res=sf_res,
                    score_res=score_res,
                    preliminary_risk=prelim_risk,
                    cfg=cfg,
                    scan_session_iso=scan_session.isoformat(),
                    feature_snapshot_id=(f_snap or {}).get("snapshot_id"),
                )
                evaluated.append({
                    "member": m,
                    "feature_snap": f_snap,
                    "benchmark_info": b_info,
                    "hard_gates": hg_res,
                    "setup_filters": sf_res,
                    "preliminary_risk": prelim_risk,
                    "score": score_res,
                    "outcome_status": outcome_res["outcome_status"],
                    "primary_reason_code": outcome_res["primary_reason_code"],
                    "primary_reason": outcome_res["primary_reason"],
                    "all_reasons": outcome_res["all_reasons"],
                    "decision_summary": outcome_res["decision_summary"],
                })
            except Exception as exc:
                isolated_errors += 1
                logger.warning("Isolated Phase 3 screening failure for %s: %s", m["symbol"], exc)
                err_reason = make_reason(
                    "DATA_CANDLE_MISSING",
                    message=f"Isolated screening evaluation error for {m['symbol']}: {exc}",
                    observed_value=str(exc),
                    observed_unit="exception",
                    threshold_operator="==",
                    threshold_value="NONE",
                    source_feature="screening_evaluator",
                    source_snapshot_id=(f_snap or {}).get("snapshot_id"),
                    as_of_session=scan_session.isoformat(),
                    blocking=True,
                    severity=ReasonSeverity.UNKNOWN.value,
                    primary=True,
                    method_version=cfg.version,
                )
                evaluated.append({
                    "member": m,
                    "feature_snap": f_snap,
                    "benchmark_info": None,
                    "hard_gates": {"gates": {}, "all_hard_gates_passed": False},
                    "setup_filters": {"filters": {}},
                    "preliminary_risk": {"status": "ERROR"},
                    "score": {
                        "fixed_weight_points_earned": Decimal("0"),
                        "fixed_weight_points_available": Decimal("0"),
                        "unknown_points": Decimal("100"),
                        "score_coverage_pct": Decimal("0"),
                        "provisional_score_points": Decimal("0"),
                        "provisional_score_available_points": Decimal("0"),
                        "final_score_out_of_100": None,
                        "score_status": ScoreStatus.INVALID.value,
                        "score_band": None,
                        "available_profile_key": "INVALID",
                        "category_breakdown": {},
                        "components": [],
                    },
                    "outcome_status": OutcomeStatus.DATA_INCOMPLETE.value,
                    "primary_reason_code": err_reason.reason_code,
                    "primary_reason": err_reason.to_dict(),
                    "all_reasons": [err_reason],
                    "decision_summary": f"{m['symbol']}: DATA_INCOMPLETE due to isolated evaluation error ({exc}).",
                })

        # Stage 13: Assign comparable cohort ranks with 6-level deterministic tie-breakers
        rank_snapshots = assign_comparable_ranks(evaluated)

        # Stage 14: Persist results in bounded checkpointed batches (worker restart safe!)
        for batch_idx, start_i in enumerate(range(0, len(evaluated), self._batch_size)):
            part_key = f"screen_batch_{batch_idx:03d}"
            batch = evaluated[start_i : start_i + self._batch_size]

            with self._session_factory() as s:
                ckpt = s.scalar(
                    select(ScreeningRunCheckpoint).where(
                        ScreeningRunCheckpoint.screening_run_id == run_id,
                        ScreeningRunCheckpoint.partition_key == part_key,
                        ScreeningRunCheckpoint.status == "COMPLETED",
                    )
                )
                if ckpt is not None:
                    continue

                if fail_after_batch is not None and batch_idx == fail_after_batch:
                    r = s.get(ScreeningRun, run_id)
                    if r:
                        r.status = ScreeningRunStatus.PARTIAL.value
                        r.error_summary = f"Simulated worker failure at {part_key}."
                        s.commit()
                    raise RuntimeError(f"Simulated worker failure at {part_key}")

                for item in batch:
                    m = item["member"]
                    f_snap = item["feature_snap"] or {}
                    sc = item["score"]
                    res_row = StockScreeningResult(
                        screening_run_id=run_id,
                        security_id=m.get("instrument_id"),
                        security_key=m["security_key"],
                        symbol=m["symbol"],
                        company_name=m.get("company_name", m["symbol"]),
                        exchange=m.get("exchange", "NSE"),
                        series=m.get("series", "EQ"),
                        index_memberships_json=json.dumps(m.get("memberships") or []),
                        scan_session=scan_session,
                        outcome_status=item["outcome_status"],
                        primary_reason_code=item["primary_reason_code"],
                        decision_summary=item["decision_summary"],
                        fixed_weight_points_earned=sc["fixed_weight_points_earned"],
                        fixed_weight_points_available=sc["fixed_weight_points_available"],
                        unknown_points=sc["unknown_points"],
                        score_coverage_pct=sc["score_coverage_pct"],
                        provisional_score_points=sc["provisional_score_points"],
                        provisional_score_available_points=sc["provisional_score_available_points"],
                        final_score_out_of_100=sc["final_score_out_of_100"],
                        score_status=sc["score_status"],
                        score_band=sc["score_band"],
                        rank=item["rank"],
                        rank_cohort_id=item["rank_cohort_id"],
                        rank_comparability_status=item["rank_comparability_status"],
                        rs_excess_nifty_5d=(
                            Decimal(str(f_snap["rs_excess_nifty_5d"]))
                            if f_snap.get("rs_excess_nifty_5d") is not None
                            else None
                        ),
                        benchmark_code=f_snap.get("benchmark_code"),
                        benchmark_type=f_snap.get("benchmark_type", "NONE"),
                        benchmark_is_proxy=bool(f_snap.get("benchmark_is_proxy")),
                        hard_gate_summary_json=json.dumps(item["hard_gates"]["gates"]),
                        setup_filter_summary_json=json.dumps(item["setup_filters"]["filters"]),
                        benchmark_resolution_json=json.dumps({
                            "benchmark_type": f_snap.get("benchmark_type"),
                            "benchmark_code": f_snap.get("benchmark_code"),
                            "benchmark_is_proxy": bool(f_snap.get("benchmark_is_proxy")),
                            "peer_count": f_snap.get("benchmark_peer_count"),
                            "resolution_reason": f_snap.get("benchmark_resolution_reason"),
                            "benchmark_info": item["benchmark_info"],
                        }),
                        preliminary_risk_json=json.dumps(item["preliminary_risk"]),
                        evidence_summary_json=json.dumps({
                            "category_breakdown": sc["category_breakdown"],
                            "tie_break_evidence": item.get("tie_break_evidence") or {},
                            "feature_snapshot_summary": {
                                "adjusted_close": f_snap.get("adjusted_close"),
                                "return_1d": f_snap.get("return_1d"),
                                "return_3d": f_snap.get("return_3d"),
                                "return_5d": f_snap.get("return_5d"),
                                "rs_excess_nifty_5d": f_snap.get("rs_excess_nifty_5d"),
                                "rs_excess_benchmark_5d": f_snap.get("rs_excess_benchmark_5d"),
                                "close_above_ema20": f_snap.get("close_above_ema20"),
                                "close_above_ema50": f_snap.get("close_above_ema50"),
                                "ema20_slope_5": f_snap.get("ema20_slope_5"),
                                "ema20_rising_5d": f_snap.get("ema20_rising_5d"),
                                "breakout_type": f_snap.get("breakout_type"),
                                "breakout_state": f_snap.get("breakout_state"),
                                "breakout_reference_level": f_snap.get("breakout_reference_level"),
                                "breakout_distance_pct": f_snap.get("breakout_distance_pct"),
                                "volume_ratio_20d_mean": f_snap.get("volume_ratio_20d_mean"),
                                "delivery_pct": f_snap.get("delivery_pct"),
                                "delivery_prior_20d_median_pct": f_snap.get("delivery_prior_20d_median_pct"),
                                "delivery_ratio_20d": f_snap.get("delivery_ratio_20d"),
                                "delivery_state": f_snap.get("delivery_state"),
                                "price_structure_state": f_snap.get("price_structure_state"),
                            },
                        }),
                        feature_snapshot_id=f_snap.get("snapshot_id"),
                        phase1_snapshot_bundle_id=bundle_id,
                        feature_set_version=f_snap.get("feature_set_version", p2_run.feature_set_version),
                        model_version=cfg.version,
                        config_hash=cfg.config_hash,
                    )
                    s.add(res_row)
                    s.flush()

                    for comp in sc["components"]:
                        s.add(
                            StockScreeningScoreComponent(
                                screening_result_id=res_row.id,
                                category_code=comp.category_code,
                                component_code=comp.component_code,
                                max_points=comp.max_points,
                                awarded_points=comp.awarded_points,
                                available_points=comp.available_points,
                                unknown_points=comp.unknown_points,
                                input_value_json=json.dumps(comp.input_value, default=str),
                                threshold_json=json.dumps(comp.threshold, default=str),
                                feature_snapshot_id=comp.feature_snapshot_id,
                                component_status=comp.component_status,
                                explanation_template_code=comp.explanation_template_code,
                                method_version=comp.method_version,
                            )
                        )

                    for rr in item["all_reasons"]:
                        s.add(
                            StockScreeningReason(
                                screening_result_id=res_row.id,
                                reason_code=rr.reason_code,
                                severity=rr.severity,
                                category=rr.category,
                                title=rr.title,
                                message=rr.message,
                                observed_value_json=json.dumps(rr.observed_value, default=str),
                                threshold_json=json.dumps({"operator": rr.threshold_operator, "value": rr.threshold_value}, default=str),
                                source_feature=rr.source_feature,
                                source_snapshot_id=rr.source_snapshot_id,
                                blocking=rr.blocking,
                                is_primary=rr.primary,
                                reconsider_when=rr.reconsider_when,
                            )
                        )

                s.add(
                    ScreeningRunCheckpoint(
                        screening_run_id=run_id,
                        partition_key=part_key,
                        status="COMPLETED",
                        processed_count=len(batch),
                        attempt_count=1,
                    )
                )
                s.commit()

        # Persist rank snapshots & finalize run ONLY after completeness invariant passes!
        elapsed = round(time.perf_counter() - t0, 3)
        with self._session_factory() as s:
            existing_ranks = s.scalar(
                select(func.count(ScreeningRankSnapshot.id)).where(ScreeningRankSnapshot.screening_run_id == run_id)
            )
            if not existing_ranks:
                for rs in rank_snapshots:
                    s.add(
                        ScreeningRankSnapshot(
                            screening_run_id=run_id,
                            rank_cohort_id=rs["rank_cohort_id"],
                            security_id=rs["security_id"],
                            security_key=rs["security_key"],
                            symbol=rs["symbol"],
                            rank=rs["rank"],
                            rank_score_points=rs["rank_score_points"],
                            rank_available_points=rs["rank_available_points"],
                            rank_method=rs["rank_method"],
                            tie_break_evidence_json=json.dumps(rs["tie_break_evidence"], default=str),
                        )
                    )

            all_persisted = s.scalars(
                select(StockScreeningResult).where(StockScreeningResult.screening_run_id == run_id)
            ).all()
            terminal_cnt = len(all_persisted)
            expected_cnt = len(members)

            counts = {st.value: 0 for st in OutcomeStatus}
            for row in all_persisted:
                counts[row.outcome_status] = counts.get(row.outcome_status, 0) + 1

            # Coverage by index (memberships may overlap — labelled explicitly!)
            cov_by_idx: list[dict[str, Any]] = []
            for code in ALLOWED_INDICES:
                in_idx = [r for r in all_persisted if code in json.loads(r.index_memberships_json or "[]")]
                cov_by_idx.append({
                    "index_code": code,
                    "expected_count": sum(1 for m in members if code in (m.get("memberships") or [])),
                    "terminal_count": len(in_idx),
                    "provisional_candidates": sum(1 for r in in_idx if r.outcome_status == OutcomeStatus.PROVISIONAL_CANDIDATE.value),
                    "trade_candidates": sum(1 for r in in_idx if r.outcome_status == OutcomeStatus.TRADE_CANDIDATE.value),
                    "pre_breakout_watchlist": sum(1 for r in in_idx if r.outcome_status == OutcomeStatus.PRE_BREAKOUT_WATCHLIST.value),
                    "watchlist": sum(1 for r in in_idx if r.outcome_status == OutcomeStatus.WATCHLIST.value),
                    "rejected": sum(1 for r in in_idx if r.outcome_status == OutcomeStatus.REJECTED.value),
                    "blocked": sum(1 for r in in_idx if r.outcome_status == OutcomeStatus.BLOCKED.value),
                    "data_incomplete": sum(1 for r in in_idx if r.outcome_status == OutcomeStatus.DATA_INCOMPLETE.value),
                })

            benchmarks_summary = sorted(
                [
                    *[
                        b for b in benchmark_info_by_key.values()
                        if b["benchmark_type"] == "SECTOR_INDEX"
                    ],
                    *peer_summary_by_base.values(),
                ],
                key=lambda x: (x["rs_vs_nifty_5d"] is not None, x["rs_vs_nifty_5d"] or -999.0),
                reverse=True,
            )

            alerts: list[str] = []
            if terminal_cnt != expected_cnt:
                alerts.append(f"Completeness invariant violated: terminal={terminal_cnt} != expected={expected_cnt}.")
            if isolated_errors > 0:
                alerts.append(f"{isolated_errors} securities had isolated evaluation errors (marked DATA_INCOMPLETE).")

            # Completeness invariant (Section 16.2): COMPLETED ONLY if terminal_result_count == expected_security_count!
            final_status = (
                ScreeningRunStatus.COMPLETED.value
                if (terminal_cnt == expected_cnt and expected_cnt > 0)
                else ScreeningRunStatus.PARTIAL.value
            )

            if final_status == ScreeningRunStatus.COMPLETED.value:
                s.execute(
                    update(ScreeningRun)
                    .where(ScreeningRun.scan_session == scan_session, ScreeningRun.id != run_id)
                    .values(is_latest_for_session=False)
                )

            run_rec = s.get(ScreeningRun, run_id)
            if run_rec:
                run_rec.status = final_status
                run_rec.is_latest_for_session = (final_status == ScreeningRunStatus.COMPLETED.value)
                run_rec.terminal_result_count = terminal_cnt
                run_rec.eligible_count = sum(
                    1 for r in all_persisted
                    if r.outcome_status not in {OutcomeStatus.BLOCKED.value, OutcomeStatus.DATA_INCOMPLETE.value, OutcomeStatus.NOT_IN_UNIVERSE.value}
                )
                run_rec.candidate_count = counts[OutcomeStatus.PROVISIONAL_CANDIDATE.value] + counts[OutcomeStatus.TRADE_CANDIDATE.value]
                run_rec.pre_breakout_count = counts[OutcomeStatus.PRE_BREAKOUT_WATCHLIST.value]
                run_rec.watchlist_count = counts[OutcomeStatus.WATCHLIST.value]
                run_rec.rejected_count = counts[OutcomeStatus.REJECTED.value]
                run_rec.blocked_count = counts[OutcomeStatus.BLOCKED.value]
                run_rec.data_incomplete_count = counts[OutcomeStatus.DATA_INCOMPLETE.value]
                run_rec.market_score_json = json.dumps({
                    "regime": market_score_bundle["regime"],
                    "earned_points": float(market_score_bundle["earned_points"]),
                    "available_points": float(market_score_bundle["available_points"]),
                    "unknown_points": float(market_score_bundle["unknown_points"]),
                    "max_points": float(market_score_bundle["max_points"]),
                    "components": [c.to_dict() for c in market_score_bundle["components"]],
                    "breadth": universe_breadth,
                })
                run_rec.benchmarks_summary_json = json.dumps(benchmarks_summary)
                run_rec.coverage_by_index_json = json.dumps(cov_by_idx)
                run_rec.alerts_json = json.dumps(alerts)
                run_rec.metrics_json = json.dumps({
                    "duration_seconds": elapsed,
                    "expected_securities": expected_cnt,
                    "terminal_results": terminal_cnt,
                    "isolated_errors": isolated_errors,
                    "outcome_counts": counts,
                    "multi_index_overlap_count": sum(1 for m in members if len(m.get("memberships") or []) > 1),
                    "percentile_populations": {
                        "rs_nifty_5d": universe_percentiles["rs_nifty_5d"]["population_size"],
                        "rs_bench_5d": universe_percentiles["rs_bench_5d"]["population_size"],
                    },
                })
                run_rec.completed_at = _utcnow()
                run_rec.duration_seconds = elapsed
                s.commit()

        return self.get_run_summary(run_id)

    def submit_background_replay(self, scan_session: date, *, replay_reason: str = "ADMIN_REPLAY") -> dict[str, Any]:
        _P3_BG_EXECUTOR.submit(
            self.run_screening_for_session,
            scan_session,
            force_new=True,
            replay_reason=replay_reason,
        )
        return {
            "status": "QUEUED",
            "scan_session": scan_session.isoformat(),
            "replay_reason": replay_reason,
            "model_version": self._cfg.version,
        }

    def get_run_summary(self, run_id: str) -> dict[str, Any]:
        with self._session_factory() as s:
            r = s.get(ScreeningRun, run_id)
            if r is None:
                raise ValueError(f"Screening run {run_id} not found.")
            return {
                "run_id": r.id,
                "scan_session": r.scan_session.isoformat(),
                "status": r.status,
                "is_latest_for_session": r.is_latest_for_session,
                "expected_security_count": r.expected_security_count,
                "terminal_result_count": r.terminal_result_count,
                "eligible_count": r.eligible_count,
                "candidate_count": r.candidate_count,
                "pre_breakout_count": r.pre_breakout_count,
                "watchlist_count": r.watchlist_count,
                "rejected_count": r.rejected_count,
                "blocked_count": r.blocked_count,
                "data_incomplete_count": r.data_incomplete_count,
                "input_snapshot_bundle_id": r.input_snapshot_bundle_id,
                "phase1_run_id": r.phase1_run_id,
                "phase2_run_id": r.phase2_run_id,
                "model_version": r.model_version,
                "config_hash": r.config_hash,
                "data_mode": r.data_mode,
                "market_score": json.loads(r.market_score_json or "{}"),
                "benchmarks": json.loads(r.benchmarks_summary_json or "[]"),
                "coverage_by_index": json.loads(r.coverage_by_index_json or "[]"),
                "metrics": json.loads(r.metrics_json or "{}"),
                "alerts": json.loads(r.alerts_json or "[]"),
                "supersedes_run_id": r.supersedes_run_id,
                "replay_reason": r.replay_reason,
                "error_summary": r.error_summary,
                "started_at": r.started_at.isoformat(),
                "completed_at": r.completed_at.isoformat() if r.completed_at else None,
                "duration_seconds": r.duration_seconds,
            }
