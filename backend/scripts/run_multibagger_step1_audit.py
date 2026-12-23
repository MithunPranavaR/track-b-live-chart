"""CLI Runner for Multibagger Lab Step 1 — Six-Benchmark Exact 5-Year Wealth Audit."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.multibagger.step1_service import run_step1_six_benchmark_audit
from app.storage.database import SessionLocal, initialize_database


def main() -> int:
    initialize_database()
    with SessionLocal() as session:
        res = run_step1_six_benchmark_audit(session)
    # Print concise verified summary
    brief = {
        "run_id": res["run_id"],
        "as_of_date": res["as_of_date"],
        "future_events_verdict": res["future_dated_events_pit_audit"]["provenance_verdict"],
        "future_event_date_rows": res["future_dated_events_pit_audit"]["rows_with_event_date_gt_as_of"],
        "future_announcement_date_rows": res["future_dated_events_pit_audit"]["rows_with_announcement_date_gt_as_of"],
        "benchmarks": [
            {
                "symbol": b["identity"]["symbol"],
                "listing_date": b["identity"]["listing_date"],
                "qualifies_5y": b["qualifies_5y_multibagger"],
                "win_a_5y_mult": b["window_a_2021_to_2026_exact_5y"].get("terminal_wealth_multiple"),
                "win_a_net_inr": b["window_a_2021_to_2026_exact_5y"].get("net_post_cost_zerodha_ending_inr"),
                "win_a_div_inr": b["window_a_2021_to_2026_exact_5y"].get("cash_dividends_total_inr"),
                "win_b_5y_mult": b["window_b_trailing_exact_5y"].get("terminal_wealth_multiple"),
                "win_b_net_inr": b["window_b_trailing_exact_5y"].get("net_post_cost_zerodha_ending_inr"),
                "monthly_2021_pass_5x": f"{b['monthly_2021_cohorts_summary']['cohorts_passing_5x_terminal']}/{b['monthly_2021_cohorts_summary']['cohorts_completed']}",
                "info_21_latest_mult": b["info_only_2021_to_latest_non_5y"].get("terminal_wealth_multiple"),
                "bars_2011_2026": b["price_data_quality"]["total_valid_bars"],
                "pre_listing_removed": b["price_data_quality"]["pre_listing_provider_artifacts_removed"],
                "qtrs_2025_2026": b["filings_pit_coverage"]["financial_quarters_2025_2026"],
            }
            for b in res["benchmarks"]
        ],
    }
    print(json.dumps(brief, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
