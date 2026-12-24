"""Execute the Complete Scientific-Integrity Purged Multibagger Lab Pipeline (End-to-End).

Runs in strict order:
1. Build mathematically zero-overlap purged 5Y cohorts:
   `EARLIER_5Y_2016_2021` (2016-01-01 -> 2021-01-01) vs `WINDOW_A_PURGED_2021_2026` (2021-01-04 -> 2026-01-05)
2. Step 4 — Common DNA + Split/Size Look-Ahead Audit + Within-Sector Incremental Lift Audit
3. Step 3 — Build ALL discovered historical 5x+ winner forensic dossiers (335+ + 6 benchmarks) with Earliest Inflection Point + Random 20-Card Audit
4. Step 5 & 5A — Build ALL ~296 Individual Winner Screeners + Purged Zero-Overlap ML & Baseline Validation (Equal-N Failure % + Within-Sector Test + Old Overlapping Baseline Reference)
5. Step 6 — Score broad active NSE Mainboard universe (+ SME separate lane)
6. Workstream 6 — Freeze initial Immutable Prospective Tracking Snapshot & evaluate horizons
7. Canonical Universe, Dataset Totals & Historical Winner Dossier Reconciliation
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import desc, select

from app.multibagger.ca_proofs import MB_ARTIFACT_DIR
from app.multibagger.candidate_engine import run_current_nse_candidate_screener
from app.multibagger.common_dna import ensure_purged_zero_overlap_cohorts, run_common_dna_discovery
from app.multibagger.models import MbAuditRun
from app.multibagger.prospective_tracker import evaluate_prospective_ledger, record_prospective_snapshot
from app.multibagger.reconciliation import build_canonical_reconciliation
from app.multibagger.researcher import build_all_historical_winner_dossiers, run_twenty_card_verification_audit
from app.multibagger.screener_engine import build_common_screener_and_ml_validation
from app.storage import database as db


def main() -> None:
    t_start = time.time()
    db.initialize_database()
    assert not db._using_sqlite_fallback and db.engine.dialect.name == "postgresql", "PostgreSQL required!"

    with db.SessionLocal() as s:
        disc_run = s.scalar(
            select(MbAuditRun)
            .where(MbAuditRun.step_code == "STEP_1B_FULL_UNIVERSE_DISCOVERY")
            .order_by(desc(MbAuditRun.created_at))
            .limit(1)
        )
        assert disc_run is not None, "STEP_1B_FULL_UNIVERSE_DISCOVERY run required!"
        rid = disc_run.run_id
        print(f"[PIPELINE] discovery_run_id={rid}", flush=True)

        # 1. Purged Zero-Overlap Cohorts
        t0 = time.time()
        tr16, te21 = ensure_purged_zero_overlap_cohorts(s, rid)
        print(
            f"[1/7 PURGED_COHORTS] train_2016_2021={len(tr16)} (5x={sum(c.qualifies_terminal_5x for c in tr16)}, max_exit={max(c.exit_date for c in tr16)}) | "
            f"test_2021_2026={len(te21)} (5x={sum(c.qualifies_terminal_5x for c in te21)}, min_entry={min(c.entry_date for c in te21)}) in {time.time()-t0:.1f}s",
            flush=True,
        )

        # 2. Step 4 — Common DNA + Split/Size Audit + Within-Sector Audit
        t0 = time.time()
        dna = run_common_dna_discovery(s, discovery_run_id=rid)
        print(
            f"[2/7 COMMON_DNA] evaluated={dna['summary']['features_evaluated']} both_eras={dna['summary']['features_statistically_supported_both_eras']} "
            f"archetypes={dna['summary']['archetypes_discovered']} in {time.time()-t0:.1f}s",
            flush=True,
        )

        # 3. Step 3 — ALL Historical 5x+ Winner Dossiers (335+ + 6 benchmarks) + 20-Card Audit
        t0 = time.time()
        dos_res = build_all_historical_winner_dossiers(s, discovery_run_id=rid)
        audit20 = run_twenty_card_verification_audit(s)
        print(
            f"[3/7 WINNER_DOSSIERS] total={dos_res['total_unique_winners_processed']} inflections={dos_res['inflection_points_detected']} "
            f"buckets={dos_res['reconciliation_buckets']} | audit20={audit20['cards_passed']}/{audit20['cards_audited']} leaks={audit20['pit_leakage_violations']} in {time.time()-t0:.1f}s",
            flush=True,
        )

        # 4. Step 5 & 5A — Purged Zero-Overlap ML & Baselines + ALL ~296 Individual Winner Screeners
        t0 = time.time()
        step5 = build_common_screener_and_ml_validation(s, discovery_run_id=rid)
        print(
            f"[4/7 STEP5_PURGED_OOS] overall={step5['overall_ranking_label']} usable_feats={step5['usable_features_count']} "
            f"indiv_screeners={step5['individual_winner_screeners_count']} in {time.time()-t0:.1f}s",
            flush=True,
        )

        # 5. Step 6 — Current Broad NSE Candidate Screener
        t0 = time.time()
        cand_res = run_current_nse_candidate_screener(s)
        print(
            f"[5/7 CURRENT_SCREENER] mainboard={cand_res['mainboard_evaluated']} with_pit_fund={cand_res['mainboard_with_pit_fundamentals']} "
            f"sme={cand_res['sme_separate_lane_evaluated']} verdicts={cand_res['skeptic_verdict_breakdown']} in {time.time()-t0:.1f}s",
            flush=True,
        )

        # 6. Workstream 6 — Freeze Initial Immutable Prospective Snapshot & Evaluate Horizons
        t0 = time.time()
        prosp_rec = record_prospective_snapshot(s, scan_run_id=cand_res["run_id"])
        prosp_eval = evaluate_prospective_ledger(s)
        print(
            f"[6/7 PROSPECTIVE_LEDGER] snapshot={prosp_rec} eval={prosp_eval} in {time.time()-t0:.1f}s",
            flush=True,
        )

        # 7. Canonical Dataset & Winner Reconciliation
        t0 = time.time()
        recon = build_canonical_reconciliation(s)
        print(
            f"[7/7 CANONICAL_RECON] entities={recon['canonical_entity_total']} bars={recon['canonical_daily_bars_total']} "
            f"cas={recon['canonical_corporate_actions_total']} cohorts={recon['canonical_wealth_cohorts_total']} "
            f"winner_recon={recon['historical_winner_dossier_reconciliation']} in {time.time()-t0:.1f}s",
            flush=True,
        )

        summary = {
            "completed_utc": datetime.now(timezone.utc).isoformat(),
            "elapsed_seconds": round(time.time() - t_start, 1),
            "purged_train_companies": len(tr16),
            "purged_test_companies": len(te21),
            "dossiers": dos_res,
            "audit20": {"passed": audit20["cards_passed"], "audited": audit20["cards_audited"], "leaks": audit20["pit_leakage_violations"]},
            "step5_overall": step5["overall_ranking_label"],
            "step5_indiv_screeners": step5["individual_winner_screeners_count"],
            "candidates": {
                "mainboard": cand_res["mainboard_evaluated"],
                "with_pit_fund": cand_res["mainboard_with_pit_fundamentals"],
                "verdicts": cand_res["skeptic_verdict_breakdown"],
            },
            "prospective": prosp_rec,
            "reconciliation": recon["pit_data_totals"],
        }
        (MB_ARTIFACT_DIR / "PURGED_PIPELINE_RUN_SUMMARY.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print("PIPELINE_COMPLETE:", json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
