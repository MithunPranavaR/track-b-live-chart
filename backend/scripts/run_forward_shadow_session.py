"""Post-Holdout Forward Execution Shadow Ledger CLI (`>= 2026-12-21` ONLY).

Usage:
  python backend/scripts/run_forward_shadow_session.py --mode report
  python backend/scripts/run_forward_shadow_session.py --mode capture --date 2026-12-21
  python backend/scripts/run_forward_shadow_session.py --mode mark-exits --date 2026-12-22

Strict Governance:
- Hard-blocks any date <= 2026-12-18 (preserves 0 sealed holdout access; never replays Dec 4 signals).
- Append-only ledger (`rf_forward_shadow_ledger`); never modifies frozen v3.0 weights or risk rules.
- Separates Primary (`ZERODHA` CNC) and Secondary (`UPSTOX` CNC) benchmarks cleanly.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.research_factory.forward_shadow import (
    build_forward_shadow_report,
    capture_forward_shadow_session,
    mark_forward_shadow_exits,
)
from app.services.nse_swing.calendar_service import IST
from app.storage.database import SessionLocal, initialize_database


def main() -> int:
    parser = argparse.ArgumentParser(description="Append-only Post-Holdout Forward Execution Shadow Ledger")
    parser.add_argument("--mode", choices=["capture", "mark-exits", "report"], default="report")
    parser.add_argument("--date", default=None, help="NSE session date YYYY-MM-DD (must be > 2026-12-18)")
    args = parser.parse_args()

    initialize_database()
    obs_date = date.fromisoformat(args.date) if args.date else datetime.now(IST).date()

    with SessionLocal() as session:
        if args.mode == "capture":
            res = capture_forward_shadow_session(session, session_date=obs_date)
            rep = build_forward_shadow_report(session)
            print(json.dumps({"capture": res, "summary_status": rep["observation_status"]}, indent=2))
            return 0
        if args.mode == "mark-exits":
            res = mark_forward_shadow_exits(session, observation_date=obs_date)
            rep = build_forward_shadow_report(session)
            print(json.dumps({"mark_exits": res, "summary_status": rep["observation_status"]}, indent=2))
            return 0

        rep = build_forward_shadow_report(session)
        print(json.dumps(rep, indent=2))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
