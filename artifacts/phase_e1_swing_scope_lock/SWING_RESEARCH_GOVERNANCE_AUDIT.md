# Phase E1 — Swing Research Governance & Anti-Drift Audit

- **Generated (UTC):** `2026-12-19T10:03:57.197035+00:00`
- **Canonical Profile:** `SWING_CNC_1_TO_5_SESSIONS`
- **Dual Independent Verdicts:**
  - **Engineering Verdict:** `ENGINEERING_GO` (`37/37` pytest `exit 0`, `npm run build` `exit 0`, live HTTP + 422/400 scope-lock rejection + OpenAPI 0-live-order audit `exit 0`, `compileall` `exit 0`; Chrome CDP not connected on host profile — interactive browser click-through left for user)
  - **Swing Trading-Edge Verdict:** `NO_VALIDATED_SWING_TRADING_EDGE`

---

## 1. Global Trial Accounting & Historical Reclassification (Zero Deletions)

- **Global Trial Counter (Monotonic, Append-Only):** `689` (`564` backfilled historical + `125` Research Factory trials)
- **Registry Records Deleted or Overwritten:** `0`
- **Historical Off-Scope Separation:** All prior `10D–60D` positional runs (`POSITIONAL_OUT_OF_SCOPE`) and Track D same-day ORB / MIS runs (`INTRADAY_OUT_OF_SCOPE`) are preserved verbatim for auditability and excluded from the default active Swing leaderboard unless explicitly toggled (`include_out_of_scope=true`).

| Scope Category | Registry Records | Trials Counted |
|---|---:|---:|
| `EXPERIMENTAL_GRID_SWING` | 2 | 2 |
| `INTRADAY_OUT_OF_SCOPE` | 1 | 1 |
| `POSITIONAL_OUT_OF_SCOPE` | 40 | 40 |
| `SWING_1_TO_5D` | 88 | 646 |

---

## 2. Safeguards & Integrity Checks

| Safeguard | Verified Status | Evidence |
|---|---|---|
| **Stage 0 Plumbing & Zero-Lookahead Sanity** | `PASS (5/5)` | Random cost drag, Nifty 50 parity, 12-1M math, 100x future-shock immunity, sealed holdout lock (`5/5`). |
| **Sealed Historical Holdout Lock** | `LOCKED (0 USES)` | `2026-07-01 .. 2026-12-18`, `used_count=0`, `voided=False`. |
| **Frozen v3.0 100-pt Scoring & Weights** | `UNTOUCHED` | `git diff 9b9a922..HEAD` on `nse_swing_strategy_config.yaml` & `screening_and_scoring.py` = `0` bytes; v3.0 501-stock parity diff = `0` diffs (`config_hash=2e3cb081cd7e6e95`). |
| **Frozen Dec 4 Forward Paper Signals** | `INTACT` | `[{"scan_id": "bc3287effe40429f9b78cb06e1da09b4", "status": "PARTIAL", "processed": 501, "expected": 501, "config_hash": "2e3cb081cd7e6e95", "rows_in_db": 501}, {"scan_id": "668e86664bf94ed2b434724f8749a6c7", "status": "PARTIAL", "processed": 501, "expected": 501, "config_hash": "2e3cb081cd7e6e95", "rows_in_db": 501}, {"scan_id": "f5cd2aff82d2434ea552b16ed119a6c1", "status": "PARTIAL", "processed": 501, "expected": 501, "config_hash": "2e3cb081cd7e6e95", "rows_in_db": 501}]` |
| **Swing-Only AI Researcher Compliance** | `PASS` | `31` AI proposals in `rf_idea_backlog`; 100% constrained to `max_holding_sessions <= 5` CNC delivery with structured 8-field specs. |
| **10-Dimension Independent Skeptic** | `ACTIVE` | Enforces mandatory `SCOPE_COMPLIANCE`, `FAILS_RANDOM_PLACEBO`, survivorship, tail-trap, Cost×2 fragility, drawdown, sample size, and grid-inventory trap audits on every run. |
| **Paper-Only / Zero Live Broker Orders** | `VERIFIED` | Zero live broker order submission endpoints anywhere in `backend/app/research_factory/` or `backend/app/api/nse_swing.py`. |

---

## 3. Pre-Registered Frozen Replication Specs (Locked Prior to Any Pre-2023 Backfill)

- **`[PRE-REGISTERED REPLICATION] MOM_12_1M_CLASSIC Predictor -> 5D Swing CNC`** (`sha:ab66c4b15dc8c5a5`): `{"frozen_lead": "MOM_12_1M_CLASSIC", "hold_sessions": 5, "profile": "SWING_CNC_1_TO_5_SESSIONS", "replication_target": "PRE_2023_HISTORY", "stop_pct": 4.0, "target_pct": 6.0}`
- **`[PRE-REGISTERED REPLICATION] RS_NIFTY_20D_OUTPERF Predictor -> 5D Swing CNC`** (`sha:3c670733a2010584`): `{"frozen_lead": "RS_NIFTY_20D_OUTPERF", "hold_sessions": 5, "profile": "SWING_CNC_1_TO_5_SESSIONS", "replication_target": "PRE_2023_HISTORY", "stop_pct": 3.5, "target_pct": 5.5}`
- **`[PRE-REGISTERED REPLICATION] COMP_5D_20D + RS_NIFTY_20D Combo -> 5D Swing CNC`** (`sha:391b4ced13ad331e`): `{"features": ["COMP_RANGE_5D_20D", "RS_NIFTY_20D_OUTPERF"], "frozen_lead": "COMP_PLUS_RS_5D", "hold_sessions": 5, "profile": "SWING_CNC_1_TO_5_SESSIONS", "replication_target": "PRE_2023_HISTORY", "stop_pct": 3.5, "target_pct": 6.0}`

---

## 4. Honest Limitations Disclosed

1. **3-Year Regime Power Limit (`3.1y`):** Under strict `RF_GATES_V1_STRICT` (`NW t >= 3.0`, `DSR >= 0.95`, `PBO <= 0.10`, `Cost×2 > 0%`), `NO_VALIDATED_SWING_TRADING_EDGE` means **no edge proven yet**, not that swing alpha is mathematically impossible.
2. **Survivorship Upper Bound:** `11` historically removed constituents lack recovered OHLCV; therefore every discovery result is judged primarily by **`excess_vs_placebo_net_pct`** on the identical universe rather than raw return vs `0%`.
3. **15m Intraday Depth & Lag:** Genuine 15m bars currently end at `2026-12-04` (lagging daily bars at `2026-12-18`); syncing 15m data is required before testing 15m ORB/VWAP entry-timing improvements inside `1–5D` swing holds.
