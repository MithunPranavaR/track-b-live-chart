"""Run Unbiased Full-Universe NSE Mainboard PIT XBRL Backfill (Zero Outcome Selection Bias)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.multibagger.fast_unbiased_xbrl import ingest_unbiased_full_mainboard_xbrl
from app.storage import database as db


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--max-companies", type=int, default=None)
    parser.add_argument("--max-fin", type=int, default=24)
    parser.add_argument("--max-shp", type=int, default=20)
    args = parser.parse_args()

    db.initialize_database()
    assert not db._using_sqlite_fallback and db.engine.dialect.name == "postgresql", "PostgreSQL required!"

    with db.SessionLocal() as s:
        res = ingest_unbiased_full_mainboard_xbrl(
            s,
            company_workers=args.workers,
            max_companies=args.max_companies,
            max_fin_per_co=args.max_fin,
            max_shp_per_co=args.max_shp,
        )
        print("UNBIASED_XBRL_COMPLETE:", json.dumps(res, indent=2), flush=True)


if __name__ == "__main__":
    main()
