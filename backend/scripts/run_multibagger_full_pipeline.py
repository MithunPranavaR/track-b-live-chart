"""Resumable Full End-to-End Orchestrator for Multibagger Lab Steps 2, 3, 4, 5A, 5 & 6.

Executes sequentially with PostgreSQL persistence & resumability:
- Step 2: PIT XBRL Financial, Shareholding & Announcement Ingestion across:
    (a) All 6 benchmarks
    (b) Top discovered 5x+ historical winners (up to --max-winners)
    (c) Matched non-winner controls (so Common-DNA has genuine PIT fundamentals for BOTH winners & controls!)
    (d) Broad current liquid NSE Mainboard screening cohort
- Step 3: Individual Forensic Dossiers (6 benchmarks + all discovered 5x+ winners) + Random 20-Card Manual Audit
- Step 4: Matched Non-Winner Controls + Common-DNA Lift Tables + Empirical Archetypes
- Step 5A & 5: Per-Winner Individual Screeners + Common Screener + Purged Chronological ML Validation
- Step 6: Current Broad NSE Candidate Screener (`MULTIBAGGER_RESEARCH_SCORE_V1`) + Independent Skeptic
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import desc, select

from app.multibagger.candidate_engine import run_current_nse_candidate_screener
from app.multibagger.common_dna import build_matched_non_winner_controls, run_common_dna_discovery
from app.multibagger.models import MbAuditRun, MbCompanyMaster, MbMatchedControl, MbWealthCohort
from app.multibagger.researcher import build_historical_winner_dossier, run_twenty_card_verification_audit
from app.multibagger.screener_engine import build_common_screener_and_ml_validation
from app.multibagger.xbrl_parsers import ingest_pit_xbrl_for_companies
from app.storage import database as db


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", default="ALL", choices=["ALL", "STEP2", "STEP3", "STEP4", "STEP5", "STEP6"])
    parser.add_argument("--max-winners-xbrl", type=int, default=80)
    parser.add_argument("--max-controls-xbrl", type=int, default=80)
    parser.add_argument("--max-dossiers", type=int, default=80)
    args = parser.parse_args()

    db.initialize_database()
    assert not db._using_sqlite_fallback and db.engine.dialect.name == "postgresql", "PostgreSQL is mandatory!"

    with db.SessionLocal() as s:
        disc_run = s.scalar(
            select(MbAuditRun)
            .where(MbAuditRun.step_code == "STEP_1B_FULL_UNIVERSE_DISCOVERY")
            .order_by(desc(MbAuditRun.created_at))
            .limit(1)
        )
        if not disc_run:
            raise RuntimeError("Run Step 1B discovery first (`run_multibagger_step1b.py`)!")

        # Ensure matched controls exist before Step 2 so Step 2 ingests XBRL fundamentals for BOTH winners AND controls!
        ctrl_pre = build_matched_non_winner_controls(s, discovery_run_id=disc_run.run_id)
        print("MATCHED_CONTROLS_READY:", json.dumps(ctrl_pre), flush=True)

        if args.stage in {"ALL", "STEP2"}:
            print("\n=== STEP 2: Point-in-Time XBRL Financial, Shareholding & Announcement Ingestion ===", flush=True)
            bm_ids = list(s.scalars(select(MbCompanyMaster.company_id).where(MbCompanyMaster.is_benchmark_seed.is_(True))).all())
            win_cohs = list(
                s.scalars(
                    select(MbWealthCohort)
                    .join(MbCompanyMaster, MbCompanyMaster.company_id == MbWealthCohort.company_id)
                    .where(
                        MbWealthCohort.run_id == disc_run.run_id,
                        MbWealthCohort.cohort_type == "WINDOW_A_2021_TO_2026_EXACT_5Y",
                        MbWealthCohort.qualifies_terminal_5x.is_(True),
                        MbCompanyMaster.status == "ACTIVE",
                    )
                    .order_by(desc(MbWealthCohort.terminal_wealth_multiple))
                ).all()
            )
            win_ids = [c.company_id for c in win_cohs[: args.max_winners_xbrl]]

            ctrl_ids = list(
                s.scalars(
                    select(MbMatchedControl.control_company_id)
                    .join(MbCompanyMaster, MbCompanyMaster.company_id == MbMatchedControl.control_company_id)
                    .where(
                        MbMatchedControl.run_id == disc_run.run_id,
                        MbCompanyMaster.status == "ACTIVE",
                    )
                    .distinct()
                ).all()
            )[: args.max_controls_xbrl]

            # Interleave Winners & Matched Non-Winner Controls so BOTH groups always get balanced XBRL depth
            interleaved: list[str] = list(bm_ids)
            for i in range(max(len(win_ids), len(ctrl_ids))):
                if i < len(win_ids):
                    interleaved.append(win_ids[i])
                if i < len(ctrl_ids):
                    interleaved.append(ctrl_ids[i])
            target_cids = list(dict.fromkeys(interleaved))
            print(f"Step 2 XBRL target companies: {len(target_cids)} (6 benchmarks + {len(win_ids)} winners + {len(ctrl_ids)} matched controls)", flush=True)
            s2_stats = ingest_pit_xbrl_for_companies(
                s,
                target_cids,
                min_period_year=2017,
                max_xbrl_downloads_per_company=38,
                prefer_consolidated_when_available=True,
                include_announcements=True,
                force_reparse=False,
                download_workers=12,
            )
            print("STEP2_STATS:", json.dumps(s2_stats, indent=2), flush=True)

        if args.stage in {"ALL", "STEP3"}:
            print("\n=== STEP 3: Forensic Dossiers (6 Benchmarks + Discovered 5x+ Winners) & 20-Card Manual Audit ===", flush=True)
            bm_ids = set(s.scalars(select(MbCompanyMaster.company_id).where(MbCompanyMaster.is_benchmark_seed.is_(True))).all())
            cohs = list(
                s.scalars(
                    select(MbWealthCohort)
                    .where(
                        MbWealthCohort.run_id == disc_run.run_id,
                        MbWealthCohort.cohort_type == "WINDOW_A_2021_TO_2026_EXACT_5Y",
                    )
                    .order_by(desc(MbWealthCohort.terminal_wealth_multiple))
                ).all()
            )
            bm_cohs = [c for c in cohs if c.company_id in bm_ids]
            win_cohs = [c for c in cohs if c.qualifies_terminal_5x and c.company_id not in bm_ids][: args.max_dossiers]
            todo_cohs = bm_cohs + win_cohs
            built = 0
            for c in todo_cohs:
                co = s.get(MbCompanyMaster, c.company_id)
                if not co:
                    continue
                build_historical_winner_dossier(s, company=co, cohort=c)
                built += 1
                if built % 20 == 0:
                    s.commit()
                    print(f"[STEP3_DOSSIERS] built={built}/{len(todo_cohs)}", flush=True)
            s.commit()
            print(f"STEP3_DOSSIERS_BUILT: {built}", flush=True)
            audit20 = run_twenty_card_verification_audit(s, sample_size=20)
            print("TWENTY_CARD_AUDIT:", json.dumps({k: v for k, v in audit20.items() if k != "cards"}, indent=2), flush=True)

        if args.stage in {"ALL", "STEP4"}:
            print("\n=== STEP 4: Common Multibagger DNA Lift Tables & Empirical Archetypes ===", flush=True)
            dna = run_common_dna_discovery(s, discovery_run_id=disc_run.run_id)
            print("STEP4_DNA_SUMMARY:", json.dumps(dna["summary"], indent=2), flush=True)

        if args.stage in {"ALL", "STEP5"}:
            print("\n=== STEP 5A & 5: Per-Winner Screeners, Common Screener & Chronological ML Validation ===", flush=True)
            s5 = build_common_screener_and_ml_validation(s, discovery_run_id=disc_run.run_id)
            print("STEP5_RANKING_LABEL:", s5["overall_ranking_label"], flush=True)
            print("STEP5_INDIV_SCREENERS:", s5["individual_winner_screeners_count"], flush=True)
            for m in s5["model_comparisons_oos"]:
                print(
                    f"  {m['model_name']:28s} | 5x={m['top_decile_5x_hit_rate_pct']:5.1f}% (lift {m['lift_over_random']:4.2f}x) | "
                    f"fails={m['top_decile_failures_below_1x']:3d} | med={m['top_decile_median_5y_multiple']}x | "
                    f"ROC={m.get('roc_auc')} PR={m.get('pr_auc')} | {m['validation_status']}",
                    flush=True,
                )

        if args.stage in {"ALL", "STEP6"}:
            print("\n=== STEP 6: Current Broad NSE Candidate Screener (MULTIBAGGER_RESEARCH_SCORE_V1) ===", flush=True)
            s6 = run_current_nse_candidate_screener(s, include_sme_separate_lane=True)
            print("STEP6_SUMMARY:", json.dumps({k: v for k, v in s6.items() if k != "top_25_mainboard_preview"}, indent=2), flush=True)
            print("TOP 10 MAINBOARD CANDIDATES:", [(x["rank"], x["symbol"], x["composite_score"], x["skeptic_verdict"]) for x in s6["top_25_mainboard_preview"][:10]], flush=True)


if __name__ == "__main__":
    main()
