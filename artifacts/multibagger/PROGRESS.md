# Multibagger Lab — Resumable End-to-End Execution Tracker (`NSE_MULTIBAGGER_5Y_RESEARCH`)

> This file is updated after every milestone and ingestion checkpoint so long-running jobs never restart from zero.

| Milestone | Scope | Status | Commit | Notes |
|---|---|---|---|---|
| Step 0 & Step 1 | Audit + 6 benchmarks (`mb_*` v26, exact 5Y wealth, Integrated Filings) | DONE | `c8454c2` | 55/55 pytest, 0 bytes changed in frozen v3.0 |
| M1 — Step 1A | Top-level `Multibagger Lab` tab beside `NSE Swing Engine`, restore 11 swing tabs, pin `numpy`/`scipy`/`scikit-learn` in `backend/.venv` | DONE | `946fe2b` | `tsc -b && vite build` exit 0, `test_multibagger_step1.py` 10/10 passed |
| M2 — Pre-Full-Run Fixes | Demerger successor linking, Bonus & Rights Upstox-vs-BhavCopy proofs, Pre-2020 BhavCopy survivorship recovery, Universe-wide DQ audit (`v27`–`v28`) | DONE | committed | 5/5 bonus, 5/5 rights, CGPOWER->CROMPTON 2016–2021 = 2.18x (unlinked guard = `DEMERGER_UNVALUED_EXCLUDED`), 7/7 pre-2020 BhavCopies HTTP 200, 12/12 pytest |
| M3 — Step 1B | Full historical NSE Mainboard + Delisted + SME lane identity, 2015–2026 prices, CAs, Nifty 500 benchmark, Full Historical 5Y Multibagger Discovery | IN_PROGRESS | — | Resumable checkpointed ingestion |
| M4 — Step 2 | Point-in-Time NSE XBRL Financial (`INDAS` + `INTEGRATED_FILING`), Shareholding (`SHP`), and Announcement Parsers (`v28`) | PENDING | — | Strict `broadcast_date <= as_of_date`; NULL stays "not found" |
| M5 — Step 3 | Forensic Researcher (6 benchmarks + all discovered 5x+ winners) + Independent Skeptic + Random 20-Card Manual Verification Audit (`v29`) | PENDING | — | Strict Before-Rally / During-Rally / Hindsight split |
| M6 — Step 4, 5A & 5 | Matched Non-Winner Controls, Common-DNA Lift Tables, Empirical Archetypes, Per-Winner Screeners (5A), Common Screener & Purged Chronological ML Validation (`v30`) | PENDING | — | Company-grouped, purged 5Y windows, base rate & Nifty 500 comparison |
| M7 — Step 6 | Current Broad NSE Screener, `MULTIBAGGER_RESEARCH_SCORE_V1` (15 dims + Skeptic), Combined Overlap, Daily/Quarterly/Event-Driven Refresh, Complete 11-Section Top-Level UI | PENDING | — | Append-only score snapshots |
| M8 — Final QA | Full pytest regression, Vite production build, frozen v3.0 diff=0, zero live broker routes, real Chrome click-through verification & final requirement checklist | PENDING | — | — |
