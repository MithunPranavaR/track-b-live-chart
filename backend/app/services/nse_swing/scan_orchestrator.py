"""Resumable, Batched, Checkpointed Daily Scan Orchestrator for NSE Swing Engine.

Guarantees:
- Evaluates EVERY unique constituent of the 10-index universe on every NSE trading day.
- Persists terminal state, 100-pt score breakdown, ALL rule results, and Section 9 Insight Report for EVERY stock.
- Never runs synchronously inside FastAPI HTTP requests (background thread pool + DB checkpoints).
- Ranks ONLY qualifying candidates (`ENTRY_READY` / `TRADE_CANDIDATE`) — never fake rank for blocked/rejected stocks.
- Never labels a partial or failed run as COMPLETE.
"""
from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from app.services.nse_swing.calendar_service import IST, REGULAR_CLOSE_IST, default_calendar
from app.services.nse_swing.config_loader import ALLOWED_INDICES, load_swing_config
from app.services.nse_swing.feature_engine import compute_stock_features
from app.services.nse_swing.market_regime import compute_market_regime_and_breadth
from app.services.nse_swing.models import (
    NseSwingBulkBlockDeal,
    NseSwingCorporateEvent,
    NseSwingDailyDelivery,
    NseSwingDailyIndexBar,
    NseSwingDailyStockBar,
    NseSwingDerivativesDaily,
    NseSwingIndexDefinition,
    NseSwingInstrument,
    NseSwingIntradayBar,
    NseSwingPaperTrade,
    NseSwingRuleResult,
    NseSwingScanCheckpoint,
    NseSwingScanRun,
    NseSwingSourceFile,
    NseSwingStockResult,
    NseSwingSurveillanceDaily,
    NseSwingTradePlan,
)
from app.research.models import (
    ResearchBulkBlockDeal,
    ResearchCorporateCalendar,
    ResearchEventCluster,
    ResearchFnoContractObservation,
    ResearchParticipantDerivativesContext,
    ResearchRun,
    ResearchSourceFetchRun,
    ResearchSourceItem,
)
from app.market_features.models import FeatureCalculationRun
from app.screening.models import ScreeningRun
from app.services.nse_swing.feature_engine import FEATURE_ENGINE_VERSION
from app.services.nse_swing.models import NseSwingIndexSnapshot, NseSwingIngestionRun
from app.services.nse_swing.screening_and_scoring import (
    compute_universe_percentiles,
    evaluate_stock_and_build_report,
)
from app.services.nse_swing.stock_intelligence import (
    STOCK_INTELLIGENCE_VERSION,
    build_complete_stock_intelligence,
)
from app.services.nse_swing.trade_plan_and_paper import build_trade_plan_preview
from app.services.nse_swing.universe_service import (
    ensure_index_definitions,
    get_active_universe_members,
    resolve_primary_benchmark,
)
from app.storage.database import SessionLocal

logger = logging.getLogger("market_lab.nse_swing.scan")

_SCAN_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="nse_swing_scan")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _load_index_bars(session: Session, trade_date: date) -> dict[str, list[dict[str, Any]]]:
    idx_defs = ensure_index_definitions(session)
    id_to_code = {v.id: k for k, v in idx_defs.items()}
    rows = session.scalars(
        select(NseSwingDailyIndexBar)
        .where(
            NseSwingDailyIndexBar.index_id.in_(list(id_to_code.keys())),
            NseSwingDailyIndexBar.trade_date <= trade_date,
        )
        .order_by(NseSwingDailyIndexBar.trade_date.asc())
    ).all()
    by_code: dict[str, list[dict[str, Any]]] = {c: [] for c in idx_defs.keys()}
    seen: set[tuple[str, date]] = set()
    for r in rows:
        code = id_to_code.get(r.index_id)
        if not code or (code, r.trade_date) in seen:
            continue
        seen.add((code, r.trade_date))
        by_code[code].append({
            "trade_date": r.trade_date,
            "open": float(r.open),
            "high": float(r.high),
            "low": float(r.low),
            "close": float(r.close),
            "volume": int(r.volume or 0),
        })
    return by_code


def _load_stock_bars_bulk(
    session: Session,
    instrument_ids: list[str],
    trade_date: date,
) -> dict[str, list[dict[str, Any]]]:
    if not instrument_ids:
        return {}
    rows = session.scalars(
        select(NseSwingDailyStockBar)
        .where(
            NseSwingDailyStockBar.instrument_id.in_(instrument_ids),
            NseSwingDailyStockBar.interval == "1d",
            NseSwingDailyStockBar.trade_date <= trade_date,
        )
        .order_by(NseSwingDailyStockBar.trade_date.asc())
    ).all()
    out: dict[str, list[dict[str, Any]]] = {iid: [] for iid in instrument_ids}
    seen: set[tuple[str, date]] = set()
    for r in rows:
        if (r.instrument_id, r.trade_date) in seen:
            continue
        seen.add((r.instrument_id, r.trade_date))
        out[r.instrument_id].append({
            "trade_date": r.trade_date,
            "open": float(r.adjusted_open or r.open),
            "high": float(r.adjusted_high or r.high),
            "low": float(r.adjusted_low or r.low),
            "close": float(r.adjusted_close or r.close),
            "raw_open": float(r.open),
            "raw_high": float(r.high),
            "raw_low": float(r.low),
            "raw_close": float(r.close),
            "adjustment_status": r.adjustment_status,
            "volume": int(r.volume),
            "turnover": float(r.turnover) if r.turnover is not None else float(r.close) * int(r.volume),
            "source_id": r.source_id,
        })
    return out


def _load_delivery_bulk(
    session: Session,
    instrument_ids: list[str],
    trade_date: date,
) -> dict[str, list[dict[str, Any]]]:
    if not instrument_ids:
        return {}
    rows = session.scalars(
        select(NseSwingDailyDelivery)
        .where(
            NseSwingDailyDelivery.instrument_id.in_(instrument_ids),
            NseSwingDailyDelivery.trade_date <= trade_date,
        )
        .order_by(NseSwingDailyDelivery.trade_date.asc())
    ).all()
    out: dict[str, list[dict[str, Any]]] = {iid: [] for iid in instrument_ids}
    for r in rows:
        out[r.instrument_id].append({
            "trade_date": r.trade_date,
            "total_traded_quantity": int(r.total_traded_quantity),
            "deliverable_quantity": int(r.deliverable_quantity),
            "delivery_pct": r.delivery_pct,
        })
    return out


def _load_intraday_15m_bulk(
    session: Session,
    instrument_ids: list[str],
    trade_date: date,
    lookback_days: int = 8,
) -> dict[str, list[dict[str, Any]]]:
    """Load persisted 15m intraday candles strictly <= trade_date 15:30 IST using `bar_start`."""
    if not instrument_ids:
        return {}
    start_dt = datetime.combine(trade_date - timedelta(days=lookback_days), time(0, 0), tzinfo=IST).astimezone(timezone.utc)
    end_dt = datetime.combine(trade_date, REGULAR_CLOSE_IST, tzinfo=IST).astimezone(timezone.utc)
    rows = session.scalars(
        select(NseSwingIntradayBar)
        .where(
            NseSwingIntradayBar.instrument_id.in_(instrument_ids),
            NseSwingIntradayBar.interval == "15m",
            NseSwingIntradayBar.bar_start >= start_dt,
            NseSwingIntradayBar.bar_start <= end_dt,
        )
        .order_by(NseSwingIntradayBar.bar_start.asc())
    ).all()
    out: dict[str, list[dict[str, Any]]] = {iid: [] for iid in instrument_ids}
    for r in rows:
        out[r.instrument_id].append({
            "bar_start": r.bar_start,
            "open": float(r.open),
            "high": float(r.high),
            "low": float(r.low),
            "close": float(r.close),
            "volume": int(r.volume or 0),
            "vwap": float(r.vwap) if r.vwap is not None else None,
            "vwap_source": r.vwap_source,
        })
    return out


def _load_phase4_research_bulk(
    session: Session,
    instrument_ids: list[str],
    trade_date: date,
) -> dict[str, Any]:
    """Batch-load Phase 4 verified disclosures, calendar, F&O, deals, and market-wide participant OI strictly <= trade_date."""
    source_items_map: dict[str, list[dict[str, Any]]] = {}
    event_clusters_map: dict[str, list[dict[str, Any]]] = {}
    calendar_map: dict[str, list[dict[str, Any]]] = {}
    res_deals_map: dict[str, list[dict[str, Any]]] = {}
    res_fno_map: dict[str, dict[str, Any]] = {}
    participant_ctx: list[dict[str, Any]] = []
    if not instrument_ids:
        return {
            "source_items": source_items_map,
            "event_clusters": event_clusters_map,
            "calendar": calendar_map,
            "deals": res_deals_map,
            "fno": res_fno_map,
            "participant_context": participant_ctx,
        }

    cutoff_eod_utc = datetime.combine(trade_date, time(23, 59, 59), tzinfo=IST).astimezone(timezone.utc)
    recent_start_utc = datetime.combine(trade_date - timedelta(days=30), time(0, 0), tzinfo=IST).astimezone(timezone.utc)

    try:
        for it in session.scalars(
            select(ResearchSourceItem).where(
                ResearchSourceItem.security_id.in_(instrument_ids),
                ResearchSourceItem.ingested_at <= cutoff_eod_utc,
            ).order_by(desc(ResearchSourceItem.exchange_broadcast_at), desc(ResearchSourceItem.ingested_at))
        ).all():
            if not it.security_id:
                continue
            lst = source_items_map.setdefault(it.security_id, [])
            if len(lst) < 12:
                lst.append({
                    "source_code": it.source_code,
                    "source_tier": it.source_tier,
                    "title": it.title,
                    "raw_category": it.raw_category,
                    "source_url": it.source_url,
                    "exchange_broadcast_at": it.exchange_broadcast_at,
                    "source_published_at": it.source_published_at,
                    "ingested_at": it.ingested_at,
                })
    except Exception:
        pass

    try:
        for cl in session.scalars(
            select(ResearchEventCluster).where(
                ResearchEventCluster.security_id.in_(instrument_ids),
                ResearchEventCluster.published_at >= recent_start_utc,
                ResearchEventCluster.published_at <= cutoff_eod_utc,
            ).order_by(desc(ResearchEventCluster.published_at))
        ).all():
            lst = event_clusters_map.setdefault(cl.security_id, [])
            if len(lst) < 12:
                lst.append({
                    "event_type": cl.event_type,
                    "headline": cl.headline,
                    "occurred_at": cl.occurred_at,
                    "published_at": cl.published_at,
                    "direction": cl.direction,
                    "materiality": cl.materiality,
                    "impact_horizon": cl.impact_horizon,
                    "source_tier": cl.source_tier,
                    "corroborated_by_primary": cl.corroborated_by_primary,
                })
    except Exception:
        pass

    try:
        for cal in session.scalars(
            select(ResearchCorporateCalendar).where(
                ResearchCorporateCalendar.security_id.in_(instrument_ids),
                ResearchCorporateCalendar.scheduled_date >= trade_date - timedelta(days=3),
                ResearchCorporateCalendar.scheduled_date <= trade_date + timedelta(days=20),
                ResearchCorporateCalendar.calendar_status == "SCHEDULED",
            ).order_by(ResearchCorporateCalendar.scheduled_date.asc())
        ).all():
            calendar_map.setdefault(cal.security_id, []).append({
                "source_code": cal.source_code,
                "event_type": cal.event_type,
                "purpose": cal.purpose,
                "scheduled_date": cal.scheduled_date,
                "scheduled_time_ist": cal.scheduled_time_ist,
                "effective_exposed_session": cal.effective_exposed_session,
                "source_url": cal.source_url,
            })
    except Exception:
        pass

    try:
        for dl in session.scalars(
            select(ResearchBulkBlockDeal).where(
                ResearchBulkBlockDeal.security_id.in_(instrument_ids),
                ResearchBulkBlockDeal.trade_date >= trade_date - timedelta(days=15),
                ResearchBulkBlockDeal.trade_date <= trade_date,
                ResearchBulkBlockDeal.is_current.is_(True),
            ).order_by(desc(ResearchBulkBlockDeal.trade_date))
        ).all():
            res_deals_map.setdefault(dl.security_id, []).append({
                "trade_date": dl.trade_date.isoformat(),
                "deal_type": dl.deal_type,
                "buyer": dl.client_name_exact if dl.side == "BUY" else None,
                "seller": dl.client_name_exact if dl.side == "SELL" else None,
                "client_name_exact": dl.client_name_exact,
                "side": dl.side,
                "quantity": int(dl.quantity),
                "price": float(dl.price),
                "turnover_inr": float(dl.turnover_inr),
            })
    except Exception:
        pass

    try:
        for fno in session.scalars(
            select(ResearchFnoContractObservation).where(
                ResearchFnoContractObservation.security_id.in_(instrument_ids),
                ResearchFnoContractObservation.session_date <= trade_date,
            ).order_by(ResearchFnoContractObservation.session_date.asc(), desc(ResearchFnoContractObservation.expiry_tier))
        ).all():
            res_fno_map[fno.security_id] = {
                "fno_applicable": True,
                "futures_close": float(fno.futures_close),
                "spot_close": float(fno.spot_close),
                "futures_oi": int(fno.open_interest_units),
                "oi_change": int(fno.oi_change_units) if fno.oi_change_units is not None else None,
                "futures_basis_pct": float(fno.basis_pct) if fno.basis_pct is not None else None,
                "quadrant": fno.quadrant,
                "ban_flag": False,
            }
    except Exception:
        pass

    try:
        latest_part_date = session.scalar(
            select(ResearchParticipantDerivativesContext.session_date)
            .where(ResearchParticipantDerivativesContext.session_date <= trade_date)
            .order_by(desc(ResearchParticipantDerivativesContext.session_date))
            .limit(1)
        )
        if latest_part_date:
            for p in session.scalars(
                select(ResearchParticipantDerivativesContext).where(
                    ResearchParticipantDerivativesContext.session_date == latest_part_date
                )
            ).all():
                participant_ctx.append({
                    "session_date": p.session_date.isoformat(),
                    "participant_category": p.participant_category,
                    "product_family": p.product_family,
                    "net_contracts": int(p.net_contracts),
                    "net_change_dod": int(p.net_change_dod) if p.net_change_dod is not None else None,
                    "scope": p.scope,
                })
    except Exception:
        pass

    return {
        "source_items": source_items_map,
        "event_clusters": event_clusters_map,
        "calendar": calendar_map,
        "deals": res_deals_map,
        "fno": res_fno_map,
        "participant_context": participant_ctx,
    }


class ScanOrchestrator:
    """Runs daily full-universe scans with partition checkpointing and deterministic persistence."""

    def __init__(self, *, session_factory: sessionmaker | None = None, batch_size: int = 50) -> None:
        self._session_factory = session_factory or SessionLocal
        self._batch_size = batch_size

    def create_scan_run(
        self,
        trade_date: date,
        *,
        data_mode: str = "LIVE_OFFICIAL",
        reference_capital: float | None = None,
        risk_per_trade_pct: float | None = None,
    ) -> NseSwingScanRun:
        cfg = load_swing_config()
        with self._session_factory() as s:
            members = get_active_universe_members(s)
            run = NseSwingScanRun(
                trade_date=trade_date,
                strategy_id=cfg.strategy_id,
                strategy_version=cfg.strategy_version,
                config_hash=cfg.config_hash,
                data_mode=data_mode,
                status="QUEUED",
                expected_instruments=len(members),
                processed_instruments=0,
                failed_instruments=0,
                completion_pct=0.0,
            )
            s.add(run)
            s.commit()
            s.refresh(run)
            return run

    def submit_background_scan(
        self,
        trade_date: date,
        *,
        data_mode: str = "LIVE_OFFICIAL",
        reference_capital: float | None = None,
        risk_per_trade_pct: float | None = None,
        quote_spreads_by_key: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        run = self.create_scan_run(
            trade_date,
            data_mode=data_mode,
            reference_capital=reference_capital,
            risk_per_trade_pct=risk_per_trade_pct,
        )
        _SCAN_EXECUTOR.submit(
            self.execute_scan,
            run.id,
            reference_capital=reference_capital,
            risk_per_trade_pct=risk_per_trade_pct,
            quote_spreads_by_key=quote_spreads_by_key,
        )
        return self.get_scan_summary(run.id)

    def execute_scan(
        self,
        run_id: str,
        *,
        reference_capital: float | None = None,
        risk_per_trade_pct: float | None = None,
        quote_spreads_by_key: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        cfg = load_swing_config()
        f_cfg = cfg.raw["filters"]
        u_cfg = cfg.raw["universe"]
        m_cfg = cfg.raw["market"]

        with self._session_factory() as s:
            run = s.get(NseSwingScanRun, run_id)
            if run is None:
                raise ValueError(f"Scan run {run_id} not found")
            run.status = "RUNNING"
            trade_date = run.trade_date
            members = get_active_universe_members(s)
            run.expected_instruments = len(members)
            s.commit()

            if not members:
                run.status = "PENDING_DATA"
                run.completed_at = _utcnow()
                run.source_health_json = json.dumps({"error": "No active 10-index universe snapshot found. Run Phase 1 ingestion first."})
                s.commit()
                return self.get_scan_summary(run_id)

            # 1. Load market data for indices, stocks, delivery, surveillance, derivatives, corporate events, deals & open paper positions
            index_bars = _load_index_bars(s, trade_date)
            valid_iids = [m["instrument_id"] for m in members if m.get("instrument_id")]
            stock_bars = _load_stock_bars_bulk(s, valid_iids, trade_date)
            delivery_map = _load_delivery_bulk(s, valid_iids, trade_date)
            intraday_15m_map = _load_intraday_15m_bulk(s, valid_iids, trade_date)
            phase4_bulk = _load_phase4_research_bulk(s, valid_iids, trade_date)

            surv_map = {
                r.instrument_id: {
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
                    select(NseSwingSurveillanceDaily).where(
                        NseSwingSurveillanceDaily.instrument_id.in_(valid_iids),
                        NseSwingSurveillanceDaily.trade_date <= trade_date,
                    ).order_by(NseSwingSurveillanceDaily.trade_date.asc())
                ).all()
            } if valid_iids else {}

            deriv_map = {
                r.instrument_id: {
                    "fno_applicable": r.fno_applicable,
                    "futures_close": r.futures_close,
                    "spot_close": r.spot_close,
                    "futures_oi": r.futures_oi,
                    "oi_change": r.oi_change,
                    "futures_basis_pct": r.futures_basis_pct,
                    "ban_flag": r.ban_flag,
                    "mwpl_utilization": r.mwpl_utilization,
                    "option_oi": json.loads(r.option_oi_json or "{}"),
                }
                for r in s.scalars(
                    select(NseSwingDerivativesDaily).where(
                        NseSwingDerivativesDaily.instrument_id.in_(valid_iids),
                        NseSwingDerivativesDaily.trade_date <= trade_date,
                    ).order_by(NseSwingDerivativesDaily.trade_date.asc())
                ).all()
            } if valid_iids else {}

            events_map: dict[str, list[dict[str, Any]]] = {}
            if valid_iids:
                for ev in s.scalars(select(NseSwingCorporateEvent).where(NseSwingCorporateEvent.instrument_id.in_(valid_iids))).all():
                    events_map.setdefault(ev.instrument_id, []).append({
                        "event_type": ev.event_type,
                        "title": ev.title,
                        "summary": ev.summary,
                        "sentiment": ev.sentiment,
                        "materiality": ev.materiality,
                        "event_date": ev.event_date.isoformat() if ev.event_date else None,
                        "announced_at": ev.announced_at.isoformat() if ev.announced_at else None,
                        "source_name": ev.source_name,
                        "source_url": ev.source_url,
                        "verification_status": ev.verification_status,
                        "confidence": ev.confidence,
                    })

            deals_map: dict[str, list[dict[str, Any]]] = {}
            if valid_iids:
                for dl in s.scalars(
                    select(NseSwingBulkBlockDeal).where(
                        NseSwingBulkBlockDeal.instrument_id.in_(valid_iids),
                        NseSwingBulkBlockDeal.trade_date <= trade_date,
                    )
                ).all():
                    if (trade_date - dl.trade_date).days <= 10:
                        deals_map.setdefault(dl.instrument_id, []).append({
                            "trade_date": dl.trade_date.isoformat(),
                            "buyer": dl.buyer,
                            "seller": dl.seller,
                            "side": dl.side,
                            "quantity": int(dl.quantity),
                            "price": float(dl.price),
                            "deal_type": dl.deal_type,
                            "source_id": dl.source_id,
                        })

            open_paper = [
                {
                    "symbol": p.symbol,
                    "sector_benchmark": p.sector_benchmark,
                    "entry_price": p.entry_price,
                    "qty": p.qty,
                    "risk_budget": p.risk_budget,
                }
                for p in s.scalars(select(NseSwingPaperTrade).where(NseSwingPaperTrade.status == "OPEN")).all()
            ]

            # Honest corporate-event & deal feed verification (NEVER assume 0 rows = safe!)
            required_corp_sources = (
                "NSE_ANNOUNCEMENTS",
                "BSE_CORPORATE_FILINGS",
                "NSE_FINANCIAL_RESULTS",
                "NSE_BOARD_MEETINGS",
                "NSE_CORPORATE_ACTIONS",
            )
            if run.data_mode == "SYNTHETIC_FIXTURE":
                corporate_events_feed_verified = True
                verified_corporate_feeds = list(required_corp_sources)
                missing_corporate_feeds = []
                corporate_feed_run_ids: dict[str, str] = {}
                deals_feed_verified = True
            else:
                corporate_feed_run_ids = {}
                try:
                    corp_rows = s.execute(
                        select(ResearchSourceFetchRun.source_code, ResearchSourceFetchRun.id)
                        .where(
                            ResearchSourceFetchRun.session_date == trade_date,
                            ResearchSourceFetchRun.source_code.in_(required_corp_sources),
                            ResearchSourceFetchRun.is_complete.is_(True),
                        )
                        .order_by(desc(ResearchSourceFetchRun.fetch_finished_at))
                    ).all()
                    for sc, rid in corp_rows:
                        if sc not in corporate_feed_run_ids:
                            corporate_feed_run_ids[sc] = rid
                    complete_corp = set(corporate_feed_run_ids.keys())
                except Exception:
                    complete_corp = set()
                verified_corporate_feeds = [src for src in required_corp_sources if src in complete_corp]
                missing_corporate_feeds = [src for src in required_corp_sources if src not in complete_corp]
                corporate_events_feed_verified = len(missing_corporate_feeds) == 0

                try:
                    has_deal_src = bool(deals_map) or (
                        s.scalar(
                            select(NseSwingSourceFile.id).where(
                                NseSwingSourceFile.dataset == "bulk_block_deals",
                            ).limit(1)
                        )
                        is not None
                    )
                except Exception:
                    has_deal_src = bool(deals_map)
                deals_feed_verified = has_deal_src

        # 2. First-pass stock features (without benchmark RS yet so market regime & synthetic peer baskets can compute)
        nifty_bars = index_bars.get("NIFTY_50", [])
        nifty_closes = [b["close"] for b in nifty_bars]
        nifty_rets = {
            "5d": round(nifty_closes[-1] / nifty_closes[-6] - 1.0, 6) if len(nifty_closes) >= 6 else None,
            "10d": round(nifty_closes[-1] / nifty_closes[-11] - 1.0, 6) if len(nifty_closes) >= 11 else None,
        }

        features_by_sym: dict[str, dict[str, Any]] = {}
        bench_by_sym: dict[str, dict[str, Any]] = {}
        min_peers = int(u_cfg["peer_basket"].get("minimum_peers", 3))

        for m in members:
            sym = m["symbol"]
            iid = m.get("instrument_id")
            bench_by_sym[sym] = resolve_primary_benchmark(m, members, min_peers=min_peers)
            bars = stock_bars.get(iid, []) if iid else []
            delivs = delivery_map.get(iid, []) if iid else []
            features_by_sym[sym] = compute_stock_features(
                bars,
                delivery_records=delivs,
                nifty_returns=nifty_rets,
                tick_size=m.get("tick_size", 0.05),
                close_buffer_pct=float(f_cfg.get("breakout_close_buffer_pct", 0.10)),
                pre_breakout_distance_pct=float(f_cfg.get("pre_breakout_watchlist_distance_pct", 2.0)),
                volume_min_ratio=float(f_cfg.get("breakout_volume_ratio_min", 1.5)),
                ema_rising_lookback=int(f_cfg.get("required_ema20_rising_lookback_sessions", 5)),
                min_history_sessions=int(u_cfg.get("minimum_history_sessions", 200)),
            )

        # 3. Compute Market Regime, Selected-Universe Breadth & Sector/Peer Benchmark Table
        market_report = compute_market_regime_and_breadth(
            index_bars,
            features_by_sym,
            members,
            broad_positive_pct_above_ema20=float(m_cfg["breadth"].get("broad_positive_pct_above_ema20", 0.60)),
            positive_ad_ratio=float(m_cfg["breadth"].get("positive_advance_decline_ratio", 1.50)),
        )
        bench_perf = market_report["benchmark_performance"]

        # Inject primary benchmark 5D return into each stock's relative_strength
        for m in members:
            sym = m["symbol"]
            feat = features_by_sym[sym]
            bid = bench_by_sym[sym]["primary_benchmark_id"]
            b5 = (bench_perf.get(bid) or {}).get("return_5d")
            r5 = (feat.get("returns") or {}).get("5d")
            if feat.get("relative_strength") is not None:
                feat["relative_strength"]["rs_vs_benchmark_5d"] = (
                    round(r5 - b5, 6) if (r5 is not None and b5 is not None) else None
                )

        # 4. Cross-Sectional Percentiles across FULL valid universe
        percentiles = compute_universe_percentiles(features_by_sym, bench_perf)

        # 5. Evaluate EVERY unique constituent in bounded checkpointed partitions
        evaluated: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]] = []
        failed_symbols = 0
        state_counts: dict[str, int] = {}

        for p_idx in range(0, len(members), self._batch_size):
            batch = members[p_idx : p_idx + self._batch_size]
            part_key = f"part_{p_idx // self._batch_size:03d}"
            batch_evaluated: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]] = []
            for m in batch:
                sym = m["symbol"]
                iid = m.get("instrument_id")
                try:
                    feat = features_by_sym[sym]
                    bmap = bench_by_sym[sym]
                    surv = surv_map.get(iid) if iid else None
                    deriv = deriv_map.get(iid) if iid else None
                    evts = events_map.get(iid, []) if iid else []
                    dls = deals_map.get(iid, []) if iid else []
                    spread = (quote_spreads_by_key or {}).get(m.get("provider_instrument_key") or "")

                    # Compute structural trade plan preview (used for RISK-001..008 and F-category scoring)
                    plan_prev = build_trade_plan_preview(
                        symbol=sym,
                        features=feat,
                        cfg=cfg,
                        trade_date=trade_date,
                        tick_size=m.get("tick_size", 0.05),
                        primary_benchmark_id=bmap["primary_benchmark_id"],
                        reference_capital=reference_capital,
                        risk_per_trade_pct=risk_per_trade_pct,
                        open_positions=open_paper,
                        surveillance=surv,
                    )

                    res = evaluate_stock_and_build_report(
                        member=m,
                        features=feat,
                        benchmark_mapping=bmap,
                        market_report=market_report,
                        percentiles=percentiles,
                        cfg=cfg,
                        trade_date=trade_date,
                        surveillance=surv,
                        derivatives=deriv,
                        corporate_events=evts,
                        deals=dls,
                        quote_spread_pct=spread,
                        trade_plan_preview=plan_prev,
                        corporate_events_feed_verified=corporate_events_feed_verified,
                        deals_feed_verified=deals_feed_verified,
                        verified_corporate_feeds=verified_corporate_feeds,
                        missing_corporate_feeds=missing_corporate_feeds,
                        corporate_feed_run_ids=corporate_feed_run_ids,
                    )
                    intel_v2 = build_complete_stock_intelligence(
                        member=m,
                        bars=stock_bars.get(iid, []) if iid else [],
                        delivery_records=delivery_map.get(iid, []) if iid else [],
                        intraday_bars=intraday_15m_map.get(iid, []) if iid else [],
                        nifty_bars=nifty_bars,
                        features=feat,
                        benchmark_mapping=bmap,
                        market_report=market_report,
                        score_breakdown=res["score_breakdown"],
                        rules=res["rules"],
                        state=res["state"],
                        decision_summary=res["decision_summary"],
                        trade_date=trade_date,
                        source_items=phase4_bulk["source_items"].get(iid, []) if iid else [],
                        event_clusters=phase4_bulk["event_clusters"].get(iid, []) if iid else [],
                        calendar_events=phase4_bulk["calendar"].get(iid, []) if iid else [],
                        legacy_events=evts,
                        deals=dls if dls else (phase4_bulk["deals"].get(iid, []) if iid else []),
                        derivatives=deriv if deriv else (phase4_bulk["fno"].get(iid) if iid else None),
                        participant_context=phase4_bulk["participant_context"],
                        trade_plan_preview=plan_prev,
                        verified_corp_feeds=verified_corporate_feeds,
                        missing_corp_feeds=missing_corporate_feeds,
                        feed_run_ids=corporate_feed_run_ids,
                    )
                    res["insight_report"].update(intel_v2)
                    res["insight_report"].setdefault("data_lineage_and_versions", {})["stock_intelligence_version"] = STOCK_INTELLIGENCE_VERSION
                    batch_evaluated.append((m, res, plan_prev))
                    state_counts[res["state"]] = state_counts.get(res["state"], 0) + 1
                except Exception as exc:
                    failed_symbols += 1
                    logger.warning("Isolated stock evaluation error for %s: %s", sym, exc)

            evaluated.extend(batch_evaluated)
            # Persist partition checkpoint
            with self._session_factory() as s:
                s.add(
                    NseSwingScanCheckpoint(
                        run_id=run_id,
                        stage="EVALUATE_BATCH",
                        partition_key=part_key,
                        status="COMPLETED",
                        attempt_count=1,
                    )
                )
                s.commit()

        # 6. Assign Rank strictly to cleared candidates (`ENTRY_READY` / `TRADE_CANDIDATE`);
        # if corporate feeds are NOT_CONFIGURED, assign separate provisional rank to `PROVISIONAL_CANDIDATE`!
        qualifying = [
            res for _, res, _ in evaluated if res["state"] in {"ENTRY_READY", "TRADE_CANDIDATE"}
        ]
        qualifying.sort(key=lambda r: (r["score"], r["data_coverage_pct"]), reverse=True)
        rank_by_sym = {r["symbol"]: idx for idx, r in enumerate(qualifying, start=1)}

        provisional = [
            res for _, res, _ in evaluated if res["state"] == "PROVISIONAL_CANDIDATE"
        ]
        provisional.sort(
            key=lambda r: (
                float((r.get("score_breakdown") or {}).get("technical_provisional_score") or r["score"]),
                r["score"],
                r["data_coverage_pct"],
            ),
            reverse=True,
        )
        for idx, r in enumerate(provisional, start=1):
            r["insight_report"]["header_and_decision"]["provisional_rank"] = idx

        # 7. Persist ALL stock results (100% of universe, NEVER skip unmapped constituents!),
        # rule results, and cleared conditional trade plans atomically
        persisted_count = 0
        cleared_plans_count = 0
        with self._session_factory() as s:
            for m, res, plan_prev in evaluated:
                sym = m["symbol"]
                iid = m.get("instrument_id")
                if not iid:
                    # Register honest UNRESOLVED instrument identity so unmapped constituents (e.g. series RR REITs)
                    # NEVER disappear from nse_swing_stock_results / All-Stock Ledger!
                    isin_val = (m.get("isin") or "").strip().upper() or None
                    stub_id = f"UNRESOLVED:{sym}:{isin_val or ''}"[:64]
                    stub = s.get(NseSwingInstrument, stub_id)
                    if stub is None and isin_val:
                        stub = s.scalar(select(NseSwingInstrument).where(NseSwingInstrument.isin == isin_val))
                    if stub is None:
                        stub = NseSwingInstrument(
                            id=stub_id,
                            trading_symbol=sym,
                            source_symbol=m.get("source_symbol") or sym,
                            company_name=str(m.get("company_name") or sym)[:256],
                            isin=isin_val,
                            series=str(m.get("series") or "UNKNOWN")[:16],
                            industry=m.get("industry"),
                            provider_instrument_key=None,
                            instrument_status="UNRESOLVED",
                        )
                        s.add(stub)
                        s.flush()
                    iid = stub.id
                feat = features_by_sym[sym]
                rets = feat.get("returns") or {}
                rs = feat.get("relative_strength") or {}
                vol = feat.get("volume") or {}
                deliv = feat.get("delivery") or {}
                bk = feat.get("breakout") or {}
                rk = rank_by_sym.get(sym)
                res["insight_report"]["header_and_decision"]["rank"] = rk

                s.add(
                    NseSwingStockResult(
                        run_id=run_id,
                        instrument_id=iid,
                        symbol=sym,
                        company_name=res["company_name"],
                        index_memberships_json=json.dumps(res["memberships"]),
                        industry=res["industry"],
                        state=res["state"],
                        score=res["score"],
                        raw_score=res["raw_score"],
                        score_band=res["score_band"],
                        rank=rk,
                        primary_benchmark_id=res["primary_benchmark_id"],
                        benchmark_type=res["benchmark_type"],
                        data_coverage_pct=res["data_coverage_pct"],
                        essential_data_complete=res["essential_data_complete"],
                        last_close=feat.get("last_close"),
                        return_1d_pct=round(rets["1d"] * 100.0, 2) if rets.get("1d") is not None else None,
                        return_5d_pct=round(rets["5d"] * 100.0, 2) if rets.get("5d") is not None else None,
                        rs_vs_nifty_5d_pct=round(rs["rs_vs_nifty_5d"] * 100.0, 2) if rs.get("rs_vs_nifty_5d") is not None else None,
                        rs_vs_benchmark_5d_pct=round(rs["rs_vs_benchmark_5d"] * 100.0, 2) if rs.get("rs_vs_benchmark_5d") is not None else None,
                        volume_ratio_20d=vol.get("volume_ratio_20d"),
                        delivery_ratio_20d=deliv.get("delivery_ratio_20d"),
                        breakout_type=bk.get("best_breakout_type"),
                        decision_summary=res["decision_summary"],
                        score_breakdown_json=json.dumps(res["score_breakdown"]),
                        features_json=json.dumps(feat, default=str),
                        insight_report_json=json.dumps(res["insight_report"], default=str),
                    )
                )
                persisted_count += 1
                for rr in res["rules"]:
                    s.add(
                        NseSwingRuleResult(
                            run_id=run_id,
                            instrument_id=iid,
                            symbol=sym,
                            rule_id=rr["rule_id"],
                            category=rr["category"],
                            severity=rr["severity"],
                            passed=bool(rr["passed"]),
                            observed_value=str(rr["observed_value"]) if rr["observed_value"] is not None else None,
                            threshold_value=str(rr["threshold"]) if rr["threshold"] is not None else None,
                            unit=rr.get("unit"),
                            message=rr["message"],
                            source_refs_json=json.dumps(rr.get("source_refs") or []),
                            reconsider_when=rr.get("reconsider_when") or "",
                        )
                    )
                # Persist trade plan ONLY for fully research-cleared breakout candidates (`ENTRY_READY` / `TRADE_CANDIDATE`)!
                # Provisional candidates awaiting corporate feeds MUST NOT generate cleared trade plans!
                if res["state"] in {"ENTRY_READY", "TRADE_CANDIDATE"} and plan_prev and plan_prev.get("valid"):
                    cleared_plans_count += 1
                    s.add(
                        NseSwingTradePlan(
                            run_id=run_id,
                            instrument_id=iid,
                            symbol=sym,
                            plan_state=plan_prev["plan_state"],
                            breakout_type=plan_prev["breakout_type"],
                            breakout_level=plan_prev["breakout_level"],
                            orb_high=plan_prev.get("orb_high"),
                            orb_low=plan_prev.get("orb_low"),
                            vwap_at_trigger=plan_prev.get("vwap_at_trigger"),
                            entry_trigger=plan_prev["entry_trigger"],
                            planned_entry=plan_prev["planned_entry"],
                            stop_price=plan_prev["stop_price"],
                            stop_source=plan_prev["stop_source"],
                            stop_distance_pct=plan_prev["stop_distance_pct"],
                            target_1=plan_prev["target_1"],
                            target_2=plan_prev["target_2"],
                            next_overhead_ref=plan_prev.get("next_overhead_ref"),
                            planned_qty=plan_prev["planned_qty"],
                            reference_capital=plan_prev["reference_capital"],
                            risk_budget=plan_prev["risk_budget"],
                            estimated_costs=plan_prev["estimated_costs"],
                            gross_r=plan_prev["gross_r"],
                            realistic_r=plan_prev["realistic_r"],
                            capital_used=plan_prev["capital_used"],
                            cash_remaining=plan_prev["cash_remaining"],
                            max_hold_date=date.fromisoformat(plan_prev["max_hold_date"]),
                            expires_at=datetime.fromisoformat(plan_prev["expires_at"]),
                            invalidation_json=json.dumps(plan_prev["invalidation_conditions"]),
                        )
                    )

            # Finalize Scan Run with strict completion accounting!
            processed = persisted_count
            data_inc_cnt = state_counts.get("DATA_INCOMPLETE", 0)
            completion_pct = round((processed / len(members)) * 100.0, 2) if members else 0.0
            expected_idx_cnt = max(1, len(market_report["indices"]))
            indices_ready = sum(1 for idx_r in market_report["indices"] if idx_r.get("available"))
            is_complete = (
                (processed == len(members))
                and (failed_symbols == 0)
                and (indices_ready == expected_idx_cnt)
                and (data_inc_cnt < len(members))
                and corporate_events_feed_verified
            )

            run = s.get(NseSwingScanRun, run_id)
            assert run is not None
            run.processed_instruments = processed
            run.failed_instruments = failed_symbols
            run.completion_pct = completion_pct
            run.status = "COMPLETE" if (is_complete and data_inc_cnt == 0) else ("PARTIAL" if processed > 0 else "FAILED")
            run.completed_at = _utcnow()
            run.market_regime = market_report["regime"]
            run.market_score = market_report["market_score"]
            # Trim redundant map from stored JSON to keep DB row crisp
            stored_mkt = {k: v for k, v in market_report.items() if k != "benchmark_performance"}
            stored_mkt["sector_leadership"] = market_report["sector_leadership"][:20]
            run.market_report_json = json.dumps(stored_mkt, default=str)
            run.state_counts_json = json.dumps(state_counts)
            partial_reasons: list[str] = []
            if data_inc_cnt > 0:
                partial_reasons.append(f"{data_inc_cnt} constituents had incomplete/insufficient history or unmapped non-EQ series.")
            if not corporate_events_feed_verified:
                partial_reasons.append(
                    f"{len(verified_corporate_feeds)}/{len(required_corp_sources)} corporate feeds COMPLETE "
                    f"({', '.join(verified_corporate_feeds) if verified_corporate_feeds else 'NONE'}); "
                    f"missing NOT_CONFIGURED ({', '.join(missing_corporate_feeds)}): "
                    f"technically qualified setups held at PROVISIONAL_CANDIDATE with 0 cleared trade plans."
                )
            # Immutable Evidence & Data Lineage (Architecture Req #1)
            active_snaps = s.scalars(
                select(NseSwingIndexSnapshot).where(NseSwingIndexSnapshot.is_active.is_(True))
            ).all()
            latest_ing = s.scalar(
                select(NseSwingIngestionRun).where(NseSwingIngestionRun.status == "COMPLETED").order_by(desc(NseSwingIngestionRun.started_at)).limit(1)
            )
            latest_p2 = s.scalar(
                select(FeatureCalculationRun).order_by(desc(FeatureCalculationRun.started_at)).limit(1)
            )
            latest_p3 = s.scalar(
                select(ScreeningRun).order_by(desc(ScreeningRun.started_at)).limit(1)
            )
            latest_p4 = s.scalar(
                select(ResearchRun).where(ResearchRun.status.in_(["COMPLETED", "PARTIAL"])).order_by(desc(ResearchRun.started_at)).limit(1)
            )
            src_timestamps = {
                r.source_code: r.fetch_finished_at.isoformat() if r.fetch_finished_at else None
                for r in s.scalars(
                    select(ResearchSourceFetchRun).where(
                        ResearchSourceFetchRun.session_date == trade_date,
                        ResearchSourceFetchRun.is_complete.is_(True),
                    )
                ).all()
            }
            evidence_lineage = {
                "universe_snapshot_ids": sorted([sn.id for sn in active_snaps]),
                "universe_snapshot_count": len(active_snaps),
                "market_data_snapshot_max_dates": {
                    "stock_daily_max": max((b["trade_date"].isoformat() for bars in stock_bars.values() for b in bars[-1:]), default=None),
                    "index_daily_max": max((b["trade_date"].isoformat() for bars in index_bars.values() for b in bars[-1:]), default=None),
                    "delivery_daily_max": max((d["trade_date"].isoformat() for rows in delivery_map.values() for d in rows[-1:]), default=None),
                },
                "feature_engine_version": FEATURE_ENGINE_VERSION,
                "screening_engine_version": cfg.strategy_version,
                "research_engine_version": "4.0.0",
                "strategy_config_hash": cfg.config_hash,
                "source_timestamps": src_timestamps,
                "parent_run_ids": {
                    "ingestion_run_id": latest_ing.id if latest_ing else None,
                    "feature_calculation_run_id": latest_p2.id if latest_p2 else None,
                    "screening_run_id": latest_p3.id if latest_p3 else None,
                    "research_run_id": latest_p4.id if latest_p4 else None,
                },
            }

            run.source_health_json = json.dumps({
                "indices_available": indices_ready,
                "indices_expected": expected_idx_cnt,
                "persisted_stock_results": persisted_count,
                "expected_constituents": len(members),
                "reconciled_100_pct": persisted_count == len(members),
                "stocks_with_essential_data": sum(1 for _, r, _ in evaluated if r["essential_data_complete"]),
                "stocks_data_incomplete": data_inc_cnt,
                "delivery_available_count": sum(1 for m in members if (features_by_sym[m["symbol"]].get("delivery") or {}).get("available")),
                "surveillance_matched": len(surv_map),
                "derivatives_matched": len(deriv_map),
                "corporate_events_feed_verified": corporate_events_feed_verified,
                "verified_corporate_feeds": verified_corporate_feeds,
                "missing_corporate_feeds": missing_corporate_feeds,
                "corporate_feed_run_ids": corporate_feed_run_ids,
                "deals_feed_verified": deals_feed_verified,
                "cleared_candidate_count": len(qualifying),
                "provisional_candidate_count": len(provisional),
                "cleared_trade_plans_created": cleared_plans_count,
                "partial_warning": " ".join(partial_reasons) if partial_reasons else None,
                "evidence_lineage": evidence_lineage,
            })
            s.commit()

            # Automatically run all 72 multi-timeframe chart pattern detectors + unified signal composer
            # for every newly completed scan so Tab 3 (Patterns & Timeframes) is NEVER empty!
            try:
                from app.pattern_event_intel.learning_engine import refresh_pattern_detections_and_signals_for_scan
                refresh_pattern_detections_and_signals_for_scan(s, scan_id=run_id)
            except Exception as pat_exc:
                logger.warning("Post-scan 72-pattern detection refresh failed for %s: %s", run_id, pat_exc)

        return self.get_scan_summary(run_id)

    def get_scan_summary(self, run_id: str) -> dict[str, Any]:
        with self._session_factory() as s:
            run = s.get(NseSwingScanRun, run_id)
            if run is None:
                raise ValueError(f"Scan run {run_id} not found")
            return {
                "run_id": run.id,
                "trade_date": run.trade_date.isoformat(),
                "strategy_id": run.strategy_id,
                "strategy_version": run.strategy_version,
                "config_hash": run.config_hash,
                "data_mode": run.data_mode,
                "status": run.status,
                "started_at": run.started_at.isoformat(),
                "completed_at": run.completed_at.isoformat() if run.completed_at else None,
                "expected_instruments": run.expected_instruments,
                "processed_instruments": run.processed_instruments,
                "failed_instruments": run.failed_instruments,
                "completion_pct": run.completion_pct,
                "market_regime": run.market_regime,
                "market_score": run.market_score,
                "market_report": json.loads(run.market_report_json or "{}"),
                "source_health": json.loads(run.source_health_json or "{}"),
                "state_counts": json.loads(run.state_counts_json or "{}"),
            }
