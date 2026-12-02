"""CLI entrypoints for NSE Swing Engine Phase 1 Ingestion, Phase 2 Feature Engine & Phase 3 Screening Engine.

Usage:
    python -m app.services.nse_swing.cli migrate
    python -m app.services.nse_swing.cli backfill --sessions 300 --delivery-days 25 --report-out docs/nse_swing/phase1_ingestion_report.json
    python -m app.services.nse_swing.cli incremental --delivery-days 3
    python -m app.services.nse_swing.cli features --date 2026-11-20
    python -m app.services.nse_swing.cli screen --date 2026-11-20
    python -m app.services.nse_swing.cli scan
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from app import config
from app.market_features.service import MarketFeatureEngineService
from app.research.service import ResearchOrchestratorService
from app.screening.service import ScreeningOrchestratorService
from app.trading.service import Phase5TradingService
from app.services.nse_swing.adapters import UpstoxMarketDataAdapter
from app.services.nse_swing.calendar_service import default_calendar
from app.services.nse_swing.ingestion_orchestrator import (
    IngestionOrchestrator,
    get_history_completeness_summary,
)
from app.services.nse_swing.scan_orchestrator import ScanOrchestrator
from app.services.nse_swing.universe_service import get_universe_summary
from app.storage.database import SessionLocal, initialize_database

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("market_lab.nse_swing.cli")


def _parse_date(raw: str | None) -> date:
    if not raw:
        return default_calendar.get_latest_completed_trading_day()
    return date.fromisoformat(raw)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NSE Swing Engine Phase 1 & Daily Scan CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("migrate", help="Apply database migrations (including v5 Phase 1, v6 Phase 2 features, v7 Phase 3 screening)")

    p_bf = sub.add_parser("backfill", help="Run resumable idempotent Phase 1 INITIAL_BACKFILL")
    p_bf.add_argument("--date", default=None, help="Target trade date (YYYY-MM-DD, default latest completed session)")
    p_bf.add_argument("--sessions", type=int, default=config.INGESTION_BACKFILL_SESSIONS)
    p_bf.add_argument("--delivery-days", type=int, default=25)
    p_bf.add_argument("--max-instruments", type=int, default=None)
    p_bf.add_argument("--dry-run", action="store_true")
    p_bf.add_argument("--force-new", action="store_true")
    p_bf.add_argument("--report-out", default=None, help="Optional JSON path to write phase1_ingestion_report.json")

    p_inc = sub.add_parser("incremental", help="Run resumable idempotent DAILY_INCREMENTAL ingestion")
    p_inc.add_argument("--date", default=None)
    p_inc.add_argument("--delivery-days", type=int, default=3)
    p_inc.add_argument("--force-new", action="store_true")

    p_feat = sub.add_parser("features", help="Run deterministic Phase 2 Market & Stock Feature Engine for a session")
    p_feat.add_argument("--date", default=None, help="Target session date (YYYY-MM-DD, default latest completed session)")
    p_feat.add_argument("--force-new", action="store_true", help="Force new revision even if latest completed run exists")
    p_feat.add_argument("--replay-reason", default=None, help="Optional correction/replay reason")

    p_scr = sub.add_parser("screen", help="Run deterministic Phase 3 Eligibility, 100-Point Scoring & Explainable Ranking")
    p_scr.add_argument("--date", default=None, help="Target scan session date (YYYY-MM-DD, default latest completed session)")
    p_scr.add_argument("--force-new", action="store_true", help="Force a new run superseding any prior run for the date")
    p_scr.add_argument("--replay-reason", default=None, help="Optional replay reason")

    p_res = sub.add_parser("research", help="Run deterministic Phase 4 News, Catalysts, F&O & Complete Research Engine")
    p_res.add_argument("--date", default=None, help="Target session date (YYYY-MM-DD, default latest completed session)")
    p_res.add_argument("--force-new", action="store_true", help="Force a new research run")
    p_res.add_argument("--data-mode", default="LIVE_OFFICIAL")

    p_plans = sub.add_parser("plans", help="Generate Phase 5 conditional paper-trading plans from verified Phase 3/4 snapshots")
    p_plans.add_argument("--date", default=None, help="Source EOD Phase 3/4 scan session date (YYYY-MM-DD)")
    p_plans.add_argument("--target-date", default=None, help="Next planned session date (optional; auto-resolved via NSE calendar)")

    p_daily = sub.add_parser("daily-run", help="Execute Phase 6 unified end-to-end daily workflow (Phases 1->2->3->4->5)")
    p_daily.add_argument("--date", default=None, help="NSE trading session date (YYYY-MM-DD)")
    p_daily.add_argument("--force-new", action="store_true", help="Create a new superseding run snapshot")
    p_daily.add_argument("--data-mode", default="LIVE_OFFICIAL")

    p_scan = sub.add_parser("scan", help="Execute legacy full-universe Daily Scan on latest ingested data")
    p_scan.add_argument("--date", default=None)
    p_scan.add_argument("--capital", type=float, default=300_000.0)
    p_scan.add_argument("--risk-pct", type=float, default=0.35)

    args = parser.parse_args(argv)
    initialize_database()

    if args.cmd == "migrate":
        logger.info("Database migrations verified and applied cleanly.")
        return 0

    if args.cmd in {"backfill", "incremental"}:
        td = _parse_date(args.date)
        run_type = "INITIAL_BACKFILL" if args.cmd == "backfill" else "DAILY_INCREMENTAL"
        adapter = UpstoxMarketDataAdapter(
            max_per_second=4,
            max_per_minute=200,
            max_per_30_min=1500,
            max_retries=config.INGESTION_MAX_RETRIES,
            timeout_seconds=config.INGESTION_REQUEST_TIMEOUT_SECONDS,
        )
        orch = IngestionOrchestrator(market_provider=adapter)
        run = orch.create_or_get_run(
            run_type,
            td,
            window_sessions=getattr(args, "sessions", config.INGESTION_BACKFILL_SESSIONS),
            dry_run=getattr(args, "dry_run", False),
            force_new=args.force_new,
        )
        logger.info("Executing %s run_id=%s target_date=%s", run_type, run.id, td.isoformat())
        report = orch.execute_run(
            run.id,
            delivery_days=args.delivery_days,
            include_auxiliary=True,
            max_instruments=getattr(args, "max_instruments", None),
        )
        with SessionLocal() as s:
            univ = get_universe_summary(s)
            comp = get_history_completeness_summary(s, min_sessions=config.INGESTION_MINIMUM_HISTORY_SESSIONS)

        full_report = {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "data_provenance": "LIVE_OFFICIAL_SOURCES",
            "run_report": report,
            "universe_summary": univ,
            "history_completeness": comp,
            "provider_rate_limiter": adapter.rate_limiter_stats,
        }
        if getattr(args, "report_out", None):
            out_p = Path(args.report_out)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(full_report, indent=2, default=str), encoding="utf-8")
            logger.info("Wrote Phase 1 report to %s", out_p)

        print(json.dumps({
            "run_id": report["run_id"],
            "status": report["status"],
            "completed_count": report["completed_count"],
            "expected_count": report["expected_count"],
            "failed_count": report["failed_count"],
            "deduplicated_unique_count": univ["deduplicated_unique_count"],
            "stocks_ge_200_sessions": comp["stocks_ge_200_sessions"],
            "delivery_coverage_pct": comp["delivery_coverage_pct"],
            "indices_with_history": comp["indices_with_history"],
        }, indent=2))
        return 0 if report["status"] in {"COMPLETED", "PARTIAL"} else 1

    if args.cmd == "features":
        td = _parse_date(args.date)
        svc = MarketFeatureEngineService()
        logger.info("Executing Phase 2 Market & Stock Feature Engine for session=%s", td.isoformat())
        res = svc.run_for_session(
            td,
            force_new_revision=args.force_new,
            replay_reason=args.replay_reason,
        )
        print(json.dumps(res, indent=2, default=str))
        return 0 if res.get("status") in {"COMPLETED", "PARTIAL"} else 1

    if args.cmd == "screen":
        td = _parse_date(args.date)
        svc = ScreeningOrchestratorService()
        logger.info("Executing Phase 3 Eligibility & 100-Point Screening Engine for session=%s", td.isoformat())
        res = svc.run_screening_for_session(
            td,
            force_new=args.force_new,
            replay_reason=args.replay_reason,
        )
        print(json.dumps(res, indent=2, default=str))
        return 0 if res.get("status") in {"COMPLETED", "PARTIAL"} else 1

    if args.cmd == "research":
        td = _parse_date(args.date)
        svc = ResearchOrchestratorService()
        logger.info("Executing Phase 4 News, Catalysts, F&O & Complete Research Engine for session=%s", td.isoformat())
        res = svc.run_research_for_session(
            td,
            force_new=args.force_new,
            data_mode=args.data_mode,
        )
        print(json.dumps(res, indent=2, default=str))
        return 0 if res.get("status") in {"COMPLETED", "PARTIAL"} else 1

    if args.cmd == "plans":
        td = _parse_date(args.date)
        next_td = date.fromisoformat(args.target_date) if args.target_date else None
        svc = Phase5TradingService()
        logger.info("Generating Phase 5 conditional paper plans from source_scan_session=%s", td.isoformat())
        res = svc.generate_plans_for_session(td, target_session_date=next_td)
        print(json.dumps(res, indent=2, default=str))
        return 0

    if args.cmd == "daily-run":
        from app.platform.orchestrator import DailyPlatformOrchestrator

        td = _parse_date(args.date)
        orch = DailyPlatformOrchestrator()
        logger.info("Executing Phase 6 End-to-End Daily Orchestrator for session=%s", td.isoformat())
        res = orch.run_daily_workflow(td, force_new=args.force_new, data_mode=args.data_mode, actor="CLI_OPERATOR")
        print(json.dumps(res, indent=2, default=str))
        return 0 if res.get("status") in {"COMPLETED", "COMPLETED_WITH_WARNINGS"} else 1

    if args.cmd == "scan":
        td = _parse_date(args.date)
        orch = ScanOrchestrator()
        run = orch.create_scan_run(td, data_mode="LIVE_OFFICIAL", reference_capital=args.capital, risk_per_trade_pct=args.risk_pct)
        logger.info("Executing full-universe Daily Scan run_id=%s trade_date=%s", run.id, td.isoformat())
        summary = orch.execute_scan(run.id, reference_capital=args.capital, risk_per_trade_pct=args.risk_pct)
        sc = summary.get("state_counts") or {}
        print(json.dumps({
            "run_id": summary["run_id"],
            "trade_date": summary["trade_date"],
            "status": summary["status"],
            "expected_instruments": summary["expected_instruments"],
            "processed_instruments": summary["processed_instruments"],
            "market_regime": summary["market_regime"],
            "market_score": summary["market_score"],
            "state_counts": sc,
        }, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
