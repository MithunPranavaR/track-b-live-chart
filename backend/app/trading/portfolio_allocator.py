"""Phase 5 Atomic Portfolio Allocator, Sector & Pairwise 60D Correlation Guardrails (Section 8.4 & 15).

Non-negotiable rules:
- Enforces ALL 10 Section 8.4 portfolio constraints atomically inside a serialized DB transaction:
  1. Concurrent open + reserved positions < 3
  2. Open risk + reserved risk + new risk <= 1.00% of current equity
  3. Total deployed capital <= 75% of equity
  4. Post-entry cash reserve >= 25% of equity
  5. Single position capital <= 30% of equity
  6. Max 1 position per primary sector/peer group
  7. Pairwise 60-session daily-return Pearson correlation < 0.85 (requires >= 40 overlapping observations)
  8. Zero duplicate open/reserved position in the same security
  9. Zero unresolved `EXIT_BLOCKED_MARKET` exposure lock
  10. DB-unavailable strictly raises/blocks new fills with ZERO in-memory fallback!
- Prevents race conditions across concurrent workers via process-level + DB transaction locking (`BEGIN IMMEDIATE` on SQLite / `SELECT FOR UPDATE` on PostgreSQL).
"""
from __future__ import annotations

import math
import threading
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.services.nse_swing.models import NseSwingDailyStockBar
from app.trading.config import Phase5Config
from app.trading.contracts import OPEN_POSITION_STATUSES, sort_reason_codes_by_hierarchy
from app.trading.cost_model import q2, q4
from app.trading.models import (
    TradingMonitorControl,
    TradingPaperPosition,
    TradingPortfolioReservation,
)

# Process-level guard paired with DB transaction locking so multi-thread SQLite tests & workers serialize cleanly
_ALLOCATOR_THREAD_LOCK = threading.Lock()


class PortfolioDatabaseUnavailableError(RuntimeError):
    """Raised when DB is unavailable — strictly blocks fills with ZERO in-memory fallback!"""


def compute_pairwise_return_correlation(
    series_a: dict[date, Decimal],
    series_b: dict[date, Decimal],
    *,
    lookback_sessions: int = 60,
    min_overlapping: int = 40,
) -> dict[str, Any]:
    """Compute Pearson correlation of overlapping daily percentage returns over the latest `lookback_sessions`."""
    common_dates = sorted(set(series_a.keys()).intersection(series_b.keys()))
    # Need N+1 aligned prices to form N daily returns
    if len(common_dates) > lookback_sessions + 1:
        common_dates = common_dates[-(lookback_sessions + 1) :]

    rets_a: list[float] = []
    rets_b: list[float] = []
    for i in range(1, len(common_dates)):
        d_prev, d_cur = common_dates[i - 1], common_dates[i]
        pa0, pa1 = float(series_a[d_prev]), float(series_a[d_cur])
        pb0, pb1 = float(series_b[d_prev]), float(series_b[d_cur])
        if pa0 > 0 and pb0 > 0:
            rets_a.append((pa1 - pa0) / pa0)
            rets_b.append((pb1 - pb0) / pb0)

    n = len(rets_a)
    if n < min_overlapping:
        return {"status": "INSUFFICIENT_OVERLAP", "correlation": None, "overlapping_observations": n}

    mean_a = sum(rets_a) / float(n)
    mean_b = sum(rets_b) / float(n)
    cov = sum((a - mean_a) * (b - mean_b) for a, b in zip(rets_a, rets_b))
    var_a = sum((a - mean_a) ** 2 for a in rets_a)
    var_b = sum((b - mean_b) ** 2 for b in rets_b)
    if var_a <= 0 or var_b <= 0:
        return {"status": "ZERO_VARIANCE", "correlation": 0.0, "overlapping_observations": n}

    corr = round(cov / math.sqrt(var_a * var_b), 4)
    return {"status": "AVAILABLE", "correlation": corr, "overlapping_observations": n}


def _load_daily_close_series(
    session: Session,
    security_ids: list[str],
    as_of_session: date,
    lookback_calendar_days: int = 120,
) -> dict[str, dict[date, Decimal]]:
    if not security_ids:
        return {}
    from datetime import timedelta

    start_dt = as_of_session - timedelta(days=lookback_calendar_days)
    rows = session.execute(
        select(
            NseSwingDailyStockBar.instrument_id,
            NseSwingDailyStockBar.trade_date,
            NseSwingDailyStockBar.adjusted_close,
            NseSwingDailyStockBar.close,
        )
        .where(
            NseSwingDailyStockBar.instrument_id.in_(security_ids),
            NseSwingDailyStockBar.trade_date >= start_dt,
            NseSwingDailyStockBar.trade_date <= as_of_session,
        )
        .order_by(NseSwingDailyStockBar.trade_date.asc())
    ).all()
    out: dict[str, dict[date, Decimal]] = {sid: {} for sid in security_ids}
    for sid, td, adj_c, raw_c in rows:
        out.setdefault(sid, {})[td] = adj_c if adj_c is not None else raw_c
    return out


def compute_portfolio_state(
    session: Session,
    *,
    cfg: Phase5Config,
) -> dict[str, Any]:
    """Compute live portfolio equity, cash, deployed capital, open risk, reserved risk, and sector exposure."""
    ctrl = session.get(TradingMonitorControl, "GLOBAL")
    ref_cap = ctrl.reference_capital_inr if ctrl else Decimal(str(cfg.capital_and_risk.get("reference_capital_inr", 300000)))

    all_pos = session.scalars(select(TradingPaperPosition)).all()
    open_pos = [p for p in all_pos if p.status in OPEN_POSITION_STATUSES]
    realized_net = sum((p.realized_net_pnl_inr for p in all_pos), Decimal("0.00"))
    unrealized_net = sum((p.unrealized_net_pnl_inr or Decimal("0.00") for p in open_pos), Decimal("0.00"))

    active_resv = session.scalars(
        select(TradingPortfolioReservation).where(TradingPortfolioReservation.status == "ACTIVE")
    ).all()

    deployed_open = sum((q2(p.avg_fill_price * Decimal(p.open_qty)) for p in open_pos), Decimal("0.00"))
    deployed_reserved = sum((r.reserved_capital_inr for r in active_resv), Decimal("0.00"))
    total_deployed = q2(deployed_open + deployed_reserved)

    open_risk = sum((p.current_open_risk_inr for p in open_pos), Decimal("0.00"))
    reserved_risk = sum((r.reserved_risk_inr for r in active_resv), Decimal("0.00"))
    total_risk = q2(open_risk + reserved_risk)

    # Conservative equity: reference_capital + realized_net (do not inflate equity from unrealized gains!)
    equity = q2(ref_cap + realized_net)
    cash = q2(equity - total_deployed)
    deployed_pct = q4((total_deployed / equity) * Decimal("100")) if equity > 0 else Decimal("100")
    cash_reserve_pct = q4((cash / equity) * Decimal("100")) if equity > 0 else Decimal("0")
    open_risk_pct = q4((total_risk / equity) * Decimal("100")) if equity > 0 else Decimal("100")

    max_open_risk_pct = Decimal(str(cfg.capital_and_risk.get("max_open_portfolio_risk_pct", "1.00")))
    risk_breached = open_risk_pct > max_open_risk_pct

    sector_counts: dict[str, int] = {}
    for p in open_pos:
        sector_counts[p.sector_group] = sector_counts.get(p.sector_group, 0) + 1
    for r in active_resv:
        sector_counts[r.sector_group] = sector_counts.get(r.sector_group, 0) + 1

    blocked_exits = [p.symbol for p in open_pos if p.exitability_status == "EXIT_BLOCKED_MARKET"]

    return {
        "reference_capital_inr": ref_cap,
        "equity_inr": equity,
        "cash_inr": cash,
        "deployed_open_inr": deployed_open,
        "deployed_reserved_inr": deployed_reserved,
        "total_deployed_inr": total_deployed,
        "deployed_pct": deployed_pct,
        "cash_reserve_pct": cash_reserve_pct,
        "open_risk_inr": open_risk,
        "reserved_risk_inr": reserved_risk,
        "total_risk_inr": total_risk,
        "open_risk_pct": open_risk_pct,
        "realized_net_pnl_inr": q2(realized_net),
        "unrealized_net_pnl_inr": q2(unrealized_net),
        "open_position_count": len(open_pos),
        "active_reservation_count": len(active_resv),
        "effective_position_count": len(open_pos) + len(active_resv),
        "open_positions": open_pos,
        "active_reservations": active_resv,
        "sector_counts": sector_counts,
        "risk_limit_breached": risk_breached,
        "exit_blocked_symbols": blocked_exits,
    }


def acquire_atomic_portfolio_reservation(
    session_factory: sessionmaker,
    *,
    plan_id: str,
    security_id: str,
    symbol: str,
    sector_group: str,
    session_date: date,
    planned_qty: int,
    planned_capital_inr: Decimal,
    planned_risk_inr: Decimal,
    cfg: Phase5Config,
    worker_id: str = "worker-default",
    close_series_override: dict[str, dict[date, Decimal]] | None = None,
) -> dict[str, Any]:
    """Atomically verify ALL 10 Section 8.4 portfolio constraints and persist a `TradingPortfolioReservation`.

    Serialized across concurrent threads/workers so two simultaneous triggers CANNOT double-allocate
    the same cash, open-risk budget, max-3 position slot, or sector slot!
    If database is unavailable -> raises `PortfolioDatabaseUnavailableError` (ZERO in-memory fallback!).
    """
    cr = cfg.capital_and_risk
    max_pos = int(cr.get("max_concurrent_positions", 3))
    max_open_risk_pct = Decimal(str(cr.get("max_open_portfolio_risk_pct", "1.00")))
    max_dep_pct = Decimal(str(cr.get("max_capital_deployed_pct", "75.00")))
    min_res_pct = Decimal(str(cr.get("minimum_cash_reserve_pct", "25.00")))
    max_single_pct = Decimal(str(cr.get("max_position_capital_pct", "30.00")))
    max_per_sector = int(cr.get("same_sector_new_positions_max", 1))
    corr_cfg = cr.get("pairwise_correlation") or {}
    corr_enabled = bool(corr_cfg.get("enabled", True))
    corr_lookback = int(corr_cfg.get("lookback_sessions", 60))
    corr_min_obs = int(corr_cfg.get("minimum_overlapping_observations", 40))
    corr_max = float(corr_cfg.get("maximum_correlation", 0.85))

    with _ALLOCATOR_THREAD_LOCK:
        try:
            with session_factory() as s:
                # Acquire write lock immediately so concurrent workers cannot race on SQLite or PostgreSQL!
                if s.bind is not None and s.bind.dialect.name == "sqlite":
                    s.execute(text("BEGIN IMMEDIATE"))
                elif s.bind is not None and s.bind.dialect.name == "postgresql":
                    s.execute(select(TradingMonitorControl).where(TradingMonitorControl.id == "GLOBAL").with_for_update())

                # Idempotent check: already reserved for this plan?
                existing_r = s.scalar(
                    select(TradingPortfolioReservation).where(TradingPortfolioReservation.plan_id == plan_id)
                )
                if existing_r is not None and existing_r.status in {"ACTIVE", "CONSUMED"}:
                    return {
                        "approved": True,
                        "idempotent_reused": True,
                        "reservation_id": existing_r.id,
                        "reason_codes": [],
                        "correlations": {},
                    }

                pstate = compute_portfolio_state(s, cfg=cfg)
                reasons: list[str] = []
                equity = pstate["equity_inr"]

                # 10. Unresolved EXIT_BLOCKED_MARKET exposure lock or existing risk breach blocks ALL new entries!
                if pstate["exit_blocked_symbols"]:
                    reasons.append("EXIT_BLOCKED_MARKET")
                if pstate["risk_limit_breached"]:
                    reasons.append("PORTFOLIO_OPEN_RISK_LIMIT")

                # 8. Duplicate open or reserved security
                open_sec_ids = {p.security_id for p in pstate["open_positions"]} | {
                    r.security_id for r in pstate["active_reservations"]
                }
                if security_id in open_sec_ids:
                    reasons.append("DUPLICATE_OPEN_POSITION")

                # 1. Max concurrent positions (< 3)
                if pstate["effective_position_count"] >= max_pos:
                    reasons.append("PORTFOLIO_POSITION_LIMIT")

                # 2. Max open portfolio risk <= 1.00%
                new_risk_total = q2(pstate["total_risk_inr"] + planned_risk_inr)
                new_risk_pct = q4((new_risk_total / equity) * Decimal("100")) if equity > 0 else Decimal("100")
                if new_risk_pct > max_open_risk_pct:
                    reasons.append("PORTFOLIO_OPEN_RISK_LIMIT")

                # 3 & 4. Total deployed <= 75% AND cash reserve >= 25%
                new_dep_total = q2(pstate["total_deployed_inr"] + planned_capital_inr)
                new_dep_pct = q4((new_dep_total / equity) * Decimal("100")) if equity > 0 else Decimal("100")
                new_cash_pct = q4(((equity - new_dep_total) / equity) * Decimal("100")) if equity > 0 else Decimal("0")
                if new_dep_pct > max_dep_pct:
                    reasons.append("PORTFOLIO_DEPLOYMENT_LIMIT")
                if new_cash_pct < min_res_pct:
                    reasons.append("PORTFOLIO_CASH_RESERVE_LIMIT")

                # 5. Single position capital <= 30%
                pos_cap_pct = q4((planned_capital_inr / equity) * Decimal("100")) if equity > 0 else Decimal("100")
                if pos_cap_pct > max_single_pct:
                    reasons.append("POSITION_CAPITAL_LIMIT")

                # 6. Same primary sector/peer group limit (<= 1)
                if pstate["sector_counts"].get(sector_group, 0) >= max_per_sector:
                    reasons.append("SECTOR_EXPOSURE_LIMIT")

                # 7. Pairwise 60-session daily-return correlation < 0.85 (min 40 overlapping observations)
                corr_snapshot: dict[str, Any] = {}
                if corr_enabled and open_sec_ids:
                    all_sids = list(open_sec_ids | {security_id})
                    series_map = (
                        close_series_override
                        if close_series_override is not None
                        else _load_daily_close_series(s, all_sids, session_date)
                    )
                    cand_s = series_map.get(security_id) or {}
                    for other_sid in open_sec_ids:
                        if other_sid == security_id:
                            continue
                        cres = compute_pairwise_return_correlation(
                            cand_s,
                            series_map.get(other_sid) or {},
                            lookback_sessions=corr_lookback,
                            min_overlapping=corr_min_obs,
                        )
                        corr_snapshot[other_sid] = cres
                        if cres["status"] == "AVAILABLE" and cres["correlation"] is not None and cres["correlation"] >= corr_max:
                            reasons.append("CORRELATION_LIMIT")

                if planned_qty < 1:
                    reasons.append("NO_TRADE_SIZE_TOO_SMALL")

                ordered = sort_reason_codes_by_hierarchy(reasons)
                if ordered:
                    s.rollback()
                    return {
                        "approved": False,
                        "reservation_id": None,
                        "reason_codes": ordered,
                        "correlations": corr_snapshot,
                        "portfolio_snapshot": {
                            "equity_inr": float(equity),
                            "effective_positions": pstate["effective_position_count"],
                            "projected_open_risk_pct": float(new_risk_pct),
                            "projected_deployed_pct": float(new_dep_pct),
                            "projected_cash_reserve_pct": float(new_cash_pct),
                        },
                    }

                resv = TradingPortfolioReservation(
                    plan_id=plan_id,
                    security_id=security_id,
                    symbol=symbol,
                    sector_group=sector_group,
                    reserved_capital_inr=q2(planned_capital_inr),
                    reserved_risk_inr=q2(planned_risk_inr),
                    reserved_qty=int(planned_qty),
                    status="ACTIVE",
                    worker_id=worker_id,
                )
                s.add(resv)
                s.commit()
                return {
                    "approved": True,
                    "idempotent_reused": False,
                    "reservation_id": resv.id,
                    "reason_codes": [],
                    "correlations": corr_snapshot,
                    "portfolio_snapshot": {
                        "equity_inr": float(equity),
                        "effective_positions": pstate["effective_position_count"] + 1,
                        "projected_open_risk_pct": float(new_risk_pct),
                        "projected_deployed_pct": float(new_dep_pct),
                        "projected_cash_reserve_pct": float(new_cash_pct),
                    },
                }
        except SQLAlchemyError as exc:
            # Section 15.2: DB unavailable MUST stop creating new paper fills with ZERO in-memory fallback!
            raise PortfolioDatabaseUnavailableError(
                f"Database unavailable during atomic portfolio reservation; new paper fills blocked (no in-memory fallback): {type(exc).__name__}"
            ) from exc
