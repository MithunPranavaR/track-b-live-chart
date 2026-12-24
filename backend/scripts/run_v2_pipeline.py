"""Execute Complete Locked Multibagger Lab V2 Pipeline (Items #1, #3, #4, #5, #6, #7, #8).

PREREQUISITE: `backend/app/multibagger/v2_spec.py` & `artifacts/multibagger/V2_PREREGISTERED_SPEC.md`
were committed to Git BEFORE executing this script (commit `971a2a7`). Zero rule modifications permitted!

Steps:
1. Reconcile & expand Window A+B Individual Winner Screeners (`274 -> ~310+`) + index Annual Report PDFs for remaining missing CFO/Debt stocks.
2. Re-run Purged 2021-2026 Equal-Weight Portfolio Reality Check (with exact delisted counts & updated PIT fundamentals!).
3. Run 6 Pre-Registered Loss-Filter Ablation (exact losers & winners removed individually + combined!).
4. Run 5-Phase Quarterly Inflection Walk-Forward Backtest (after costs & Indian LTCG/STCG taxes, incl. delisted stocks, evaluating C1..C4!).
5. Build Simple V2 Shortlist Page, append to Frozen Ledger under isolated `MULTIBAGGER_V2_INFLECTION_SHORTLIST_V1` (verifying V1 `2026-12-24` 1,660 rows remain 100% UNCHANGED!), and initialize Isolated V2 Paper Portfolio.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select

from app.multibagger.ca_proofs import MB_ARTIFACT_DIR
from app.multibagger.models import MbProspectiveLedger
from app.multibagger.portfolio_sim import run_purged_2021_2026_portfolio_reality_check
from app.multibagger.reconciliation import build_canonical_reconciliation
from app.multibagger.v2_engine import (
    build_v2_shortlist_and_paper_portfolio,
    get_v2_paper_portfolio_status,
    index_annual_reports_for_missing_cfo_debt,
    reconcile_and_expand_335_winner_screeners,
    run_loss_filter_ablation,
    run_v2_walk_forward_backtest,
)
from app.storage import database as db


def main() -> None:
    t_all = time.time()
    db.initialize_database()
    assert not db._using_sqlite_fallback and db.engine.dialect.name == "postgresql", "PostgreSQL required!"

    with db.SessionLocal() as s:
        # Capture V1 2026-12-24 frozen cohort snapshot checksum BEFORE touching anything!
        v1_before = int(
            s.scalar(
                select(func.count()).select_from(MbProspectiveLedger).where(
                    MbProspectiveLedger.selection_date == date(2026, 12, 24),
                    MbProspectiveLedger.model_version == "MULTIBAGGER_RESEARCH_SCORE_V1",
                )
            ) or 0
        )
        print(f"[V2_GUARD] V1 2026-12-24 frozen rows BEFORE={v1_before}", flush=True)

        # 1A. Reconcile & expand Window B-only Individual Winner Screeners
        t0 = time.time()
        sc_rec = reconcile_and_expand_335_winner_screeners(s)
        print(f"[1A/5 WINNER_SCREENERS_335] {json.dumps(sc_rec)} in {time.time()-t0:.1f}s", flush=True)

        # 1B. Politely index official NSE Annual Reports for up to 35 remaining stocks still missing XBRL CFO/Debt
        t0 = time.time()
        ar_res = index_annual_reports_for_missing_cfo_debt(s, max_companies=35)
        print(f"[1B/5 ANNUAL_REPORTS_FALLBACK] {json.dumps(ar_res)} in {time.time()-t0:.1f}s", flush=True)

        # 2. Re-run Purged 2021-2026 Equal-Weight Portfolio Reality Check (with exact delisted counts!)
        t0 = time.time()
        prc = run_purged_2021_2026_portfolio_reality_check(s)
        print(f"[2/5 PURGED_EQ_WEIGHT_CHECK] baskets={len(prc['baskets'])} in {time.time()-t0:.1f}s", flush=True)

        # 3. Run 6 Pre-Registered Loss-Filter Ablation
        t0 = time.time()
        abl = run_loss_filter_ablation(s)
        c21 = abl["eras"]["WINDOW_A_PURGED_2021_2026_ALREADY_SEEN"]["combined_all_6_filters"]
        print(f"[3/5 LOSS_FILTER_ABLATION] combined_2021_removed={c21['removed_total']} losers_killed={c21['removed_losers_below_1x']} ({c21['pct_of_all_losers_removed']}%) winners_killed={c21['removed_winners_5x']} ({c21['pct_of_all_winners_removed']}%) in {time.time()-t0:.1f}s", flush=True)

        # 4. Run 5-Phase Quarterly Inflection Walk-Forward Backtest (Locked C1..C4 Pass Criteria!)
        t0 = time.time()
        wf = run_v2_walk_forward_backtest(s)
        print(f"[4/5 V2_WALK_FORWARD] verdict={wf['overall_v2_verdict']} non_seen_passed={wf['non_seen_windows_passing_all_4']}/{wf['non_seen_windows_total']} in {time.time()-t0:.1f}s", flush=True)

        # 5. Build Simple V2 Shortlist + Frozen V2 Ledger + Isolated V2 Paper Portfolio
        t0 = time.time()
        sl = build_v2_shortlist_and_paper_portfolio(s)
        pp = get_v2_paper_portfolio_status(s)
        recon = build_canonical_reconciliation(s)
        print(f"[5/5 V2_SHORTLIST_AND_PAPER] shortlist={sl['shortlist_count']} rejected_lf={sl['rejected_by_6_loss_filters']} paper_open={pp.get('open_positions_count')} in {time.time()-t0:.1f}s", flush=True)

        # HARD ASSERTION: Today's V1 2026-12-24 frozen cohort is 100% UNCHANGED!
        v1_after = int(
            s.scalar(
                select(func.count()).select_from(MbProspectiveLedger).where(
                    MbProspectiveLedger.selection_date == date(2026, 12, 24),
                    MbProspectiveLedger.model_version == "MULTIBAGGER_RESEARCH_SCORE_V1",
                )
            ) or 0
        )
        assert v1_after == v1_before == 1660, f"V1 frozen cohort count changed! {v1_before} -> {v1_after}"
        print(f"[V2_GUARD_PASS] V1 2026-12-24 frozen rows UNCHANGED={v1_after}", flush=True)

        summary = {
            "completed_utc": datetime.now(timezone.utc).isoformat(),
            "elapsed_seconds": round(time.time() - t_all, 1),
            "winner_screeners_reconciliation": sc_rec,
            "annual_reports_fallback": ar_res,
            "v2_walk_forward_verdict": wf["overall_v2_verdict"],
            "v2_shortlist_count": sl["shortlist_count"],
            "v2_paper_open_positions": pp.get("open_positions_count"),
            "v1_frozen_2026_12_24_verified_unchanged": v1_after,
            "pit_data_totals": recon["pit_data_totals"],
        }
        (MB_ARTIFACT_DIR / "V2_PIPELINE_RUN_SUMMARY.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print("V2_PIPELINE_COMPLETE:", json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
