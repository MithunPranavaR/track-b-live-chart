"""Resumable, Unselected Upstox V3 15-Minute Discovery Backfill CLI (`2023-11-10` .. `2026-06-30`).

Usage:
  python backend/scripts/run_unselected_15m_backfill.py                   # Run until all 493 securities complete
  python backend/scripts/run_unselected_15m_backfill.py --max-chunks 200  # Bounded batch
  python backend/scripts/run_unselected_15m_backfill.py --report-only     # Recompute coverage + CA audit only

Strict Governance:
- Covers ONLY discovery window 2023-11-10..2026-06-30 (never accesses sealed holdout 2026-07-01..2026-12-18).
- Zero signal-triggered selection (uniform <=28-day monthly-or-smaller chunks across all 493 securities).
- Respects Upstox V3 limits (<=1,850 requests / 30 min) and resumes cleanly after interruption.
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.quant_research.intraday_data import (
    UNSELECTED_DISCOVERY_END,
    UNSELECTED_DISCOVERY_START,
    acquire_unselected_discovery_15m_upstox,
    build_unselected_15m_coverage_and_ca_report,
)
from app.storage.database import SessionLocal, initialize_database


def main() -> int:
    parser = argparse.ArgumentParser(description="Resumable unselected 15m discovery backfill (493 securities)")
    parser.add_argument("--start-date", default=UNSELECTED_DISCOVERY_START.isoformat())
    parser.add_argument("--end-date", default=UNSELECTED_DISCOVERY_END.isoformat())
    parser.add_argument("--max-chunks", type=int, default=None, help="Optional cap on chunks fetched in this run")
    parser.add_argument("--workers", type=int, default=4, help="Concurrent HTTP workers (default 4)")
    parser.add_argument("--rate-per-30m", type=int, default=1850, help="Hard request cap per 30-minute rolling window")
    parser.add_argument("--report-only", action="store_true", help="Only recompute coverage & corporate-action report")
    args = parser.parse_args()

    initialize_database()
    start_d = date.fromisoformat(args.start_date)
    end_d = date.fromisoformat(args.end_date)

    stop_event = threading.Event()

    def _handle_signal(_signum, _frame):
        print("\n[Unselected-15m] Graceful shutdown requested — finishing in-flight batch and saving checkpoint...", flush=True)
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    with SessionLocal() as session:
        if args.report_only:
            rep = build_unselected_15m_coverage_and_ca_report(session, start_date=start_d, end_date=end_d)
            print(json.dumps({k: v for k, v in rep.items() if k != "per_symbol_coverage"}, indent=2))
            return 0

        res = acquire_unselected_discovery_15m_upstox(
            session,
            start_date=start_d,
            end_date=end_d,
            max_chunks=args.max_chunks,
            max_workers=args.workers,
            max_per_30m=args.rate_per_30m,
            stop_event=stop_event,
        )
        print(json.dumps(res, indent=2))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
