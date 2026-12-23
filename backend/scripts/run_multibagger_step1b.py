"""Resumable runner for Multibagger Lab Step 1B: Full NSE Universe Master, Prices, DQ Audit & 5Y Discovery."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.storage import database as db
from app.multibagger.dq_audit import run_universe_data_quality_audit
from app.multibagger.discovery_engine import run_full_historical_5y_discovery
from app.multibagger.universe_ingestion import (
    ingest_full_nse_universe_master,
    ingest_universe_daily_prices_resumable,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default="ALL_PASS1", choices=["MASTER", "PRICES_PASS1", "PRICES_PASS2", "DISCOVER", "ALL_PASS1"])
    parser.add_argument("--max-ca-fetch", type=int, default=350)
    args = parser.parse_args()

    db.initialize_database()
    assert not db._using_sqlite_fallback and db.engine.dialect.name == "postgresql", "PostgreSQL is mandatory!"

    with db.SessionLocal() as s:
        if args.mode in {"MASTER", "ALL_PASS1"}:
            print("=== STAGE 1B-1: Full NSE Universe Master + 23 BhavCopy PIT Snapshots ===", flush=True)
            m_sum = ingest_full_nse_universe_master(s)
            print(json.dumps(m_sum, indent=2), flush=True)

        if args.mode in {"PRICES_PASS1", "ALL_PASS1"}:
            print("=== STAGE 1B-2: Resumable Upstox 10Y Daily Prices (Matured Mainboard + Nifty 500 + Demerger Successors) ===", flush=True)
            p_sum = ingest_universe_daily_prices_resumable(s, pass_mode="MATURED_10Y_FIRST", max_requests_this_run=1720)
            print(json.dumps(p_sum, indent=2), flush=True)

        if args.mode == "PRICES_PASS2":
            print("=== STAGE 1B-2B: Resumable Upstox Daily Prices (Post-2021 IPOs + 2015-2016 Pre-2017 Bars) ===", flush=True)
            p2_sum = ingest_universe_daily_prices_resumable(s, pass_mode="BACKFILL_2015_AND_RECENT_IPOS", max_requests_this_run=1720)
            print(json.dumps(p2_sum, indent=2), flush=True)

        if args.mode in {"DISCOVER", "ALL_PASS1"}:
            print("=== STAGE 1B-3: Universe-Wide Data Quality Audit ===", flush=True)
            dq_sum = run_universe_data_quality_audit(s)
            print(json.dumps(dq_sum, indent=2), flush=True)

            print("=== STAGE 1B-4: Full Historical 5-Year Multibagger Discovery ===", flush=True)
            d_sum = run_full_historical_5y_discovery(s, fetch_missing_cas_for_winners=True, max_ca_fetch_count=args.max_ca_fetch)
            print(json.dumps({k: v for k, v in d_sum.items() if k != "top_50_winners_2021_windows"}, indent=2), flush=True)
            print("Top 10 Winners:", [(w["symbol"], w.get("window_a_multiple"), w.get("window_b_multiple")) for w in d_sum["top_50_winners_2021_windows"][:10]], flush=True)


if __name__ == "__main__":
    main()
