# Phase E1 — Swing-Only Scope Lock Report (`SWING_CNC_1_TO_5_SESSIONS`)

- **Generated (UTC):** `2026-12-19T10:03:57.197035+00:00`
- **Research Factory Version:** `1.0.0`
- **Canonical Execution Profile:** `SWING_CNC_1_TO_5_SESSIONS` (Max holding period `1–5` NSE sessions · Long-only cash equity · **CNC Delivery charges ONLY**)
- **Engineering Verdict:** `ENGINEERING_GO` (`37/37` pytest `exit 0`, `npm run build` `exit 0`, live HTTP/OpenAPI checks `exit 0`, `compileall` `exit 0`; note: Chrome CDP not enabled on host profile, so interactive visual browser click-through was not automated)
- **Swing Trading-Edge Verdict:** `NO_VALIDATED_SWING_TRADING_EDGE` (`0` strategies passed locked `RF_GATES_V1_STRICT`)

---

## 1. Hard Swing Scope Lock Enforcement

| Layer | Enforcement Implemented |
|---|---|
| Config (`backend/config/research_cost_model_v1.yaml`) | `swing_scope_lock` locks `canonical_profile: SWING_CNC_1_TO_5_SESSIONS`, `max_holding_sessions: 5`, `active_settlement_mode: CNC_DELIVERY`, `allow_mis_active_strategies: false`, `allow_positional_gt_5d_active_strategies: false`, `canonical_universe_locked_to_10_indices: true`. |
| Cost Engine (`cost_model.py`) | `enforce_swing_scope_lock()` raises `SwingScopeViolationError` for any `max_hold_sessions > 5` or `MIS_INTRADAY` settlement. Historical MIS calculation is strictly gated behind `allow_historical_audit_mis=True`. |
| Portfolio & Grid Simulators (`backtest_engine.py`) | Both `run_event_driven_portfolio_backtest()` and `run_multi_tranche_grid_backtest()` enforce `max_hold_sessions <= 5` and `CNC_DELIVERY` whenever `enforce_swing_scope=True` (default). |
| FastAPI Router (`research_factory/api.py`) | `RunBatchIn.horizon_override` (`1..5`), `CustomThresholdGridIn.max_hold_sessions` (`1..5`), `SubmitIdeaIn.max_holding_sessions` (`1..5`) strictly capped; `GET /experiments` defaults to `include_out_of_scope=False`. |
| Canonical 10-Index Lock (`universe_service.py`) | Adding any index outside the 10 core Nifty indices raises `ValueError` unless `experimental_opt_in=True` is explicitly passed. |
| Frontend UI (`ResearchFactoryPanel.tsx` & `DynamicIndexManagerPanel.tsx`) | Displays `SWING_CNC_1_TO_5_SESSIONS` lock badge, 1D–5D placebo strip, `Excess vs Placebo (Net)` column, capped `1–5D` interactive grid tester, and opt-in `Show Out-of-Scope Archive (10D–60D / MIS)` toggle. Zero new top-level tabs. |

---

## 2. Exact v3.0 Default 10-Index Scan Output Parity Diff (Before vs After `9343d9b`)

- **Baseline Pre-`9343d9b` Scan ID:** `e8e17c0a3e10437d819ed7efac7b797f` (created `2026-12-19T06:36:16.648054+00:00`, trade date `2026-12-18`)
- **Frozen Config & Scoring Git Diff (`9b9a922..HEAD` on `nse_swing_strategy_config.yaml` & `screening_and_scoring.py`):** `0` bytes (**0 bytes modified**)

| Verification Check | Before `9343d9b` | After `9343d9b` / HEAD | Diffs |
|---|---|---|---|
| Frozen Config SHA-256 Hash | `2e3cb081cd7e6e95` | `2e3cb081cd7e6e95` | `0` (`True`) |
| Active Index Count | `10` | `10` | `0` |
| Unique Universe Symbol Count | `501` | `501` | `0` (symbol set identical: `True`) |
| Market Regime & Score | `BROAD_RECOVERY` (`8.0`) | `BROAD_RECOVERY` (`8.0`) | `0` |
| Universe Breadth (`valid` / `pct_above_ema20`) | `497` / `0.4648` | `497` / `0.4648` | `0` |
| All 501 Stock Feature Parity (`last_close`, `1d/5d ret`, `vol_ratio`, `deliv_ratio`, `breakout_type`) | `501` baseline stocks | `501` recomputed | `0` diffs |
| **Overall v3.0 Parity Status** | — | — | **`PASS (BIT-FOR-BIT IDENTICAL)`** |

---

## 3. Canonical 10-Index Universe Reconciliation (`501 = 493 + 8`)

- **Canonical 10 Core Indices Locked:** `True` (`10/10` active, `0` non-core enabled)
- **Accounting Proof:** `501` unique securities = `493` eligible EQ/BE equities in discovery panel (`2023-11-10..2026-06-30`) + `8` explicitly accounted exclusions (`reconciles_100_pct = True`).

| Symbol | Series | Index Memberships | Full Bars | Discovery Bars | Terminal Accounting Status | Reason |
|---|---|---|---:|---:|---|---|
| `BAGMANE` | `RR` | NIFTY_SMALLCAP_250 | 0 | 0 | `BLOCKED_NON_EQUITY` | `NON_EQUITY_SERIES_RR` |
| `BIRET` | `RR` | NIFTY_SMALLCAP_250 | 0 | 0 | `BLOCKED_NON_EQUITY` | `NON_EQUITY_SERIES_RR` |
| `EMBASSY` | `RR` | NIFTY_MIDCAP_150 | 0 | 0 | `BLOCKED_NON_EQUITY` | `NON_EQUITY_SERIES_RR` |
| `HEGRAPHITE` | `BE` | NIFTY_SMALLCAP_250 | 16 | 0 | `EXCLUDED_POST_DISCOVERY` | `NO_BARS_IN_DISCOVERY_WINDOW_2023-11-10_TO_2026-06-30` |
| `VAML` | `EQ` | NIFTY_NEXT_50, NIFTY_METAL | 130 | 11 | `EXCLUDED_INSUFFICIENT_DISCOVERY_HISTORY` | `ONLY_11_SESSIONS_LT_25_REQUIRED` |
| `VEDPOWER` | `EQ` | NIFTY_SMALLCAP_250 | 130 | 11 | `EXCLUDED_INSUFFICIENT_DISCOVERY_HISTORY` | `ONLY_11_SESSIONS_LT_25_REQUIRED` |
| `VISL` | `EQ` | NIFTY_SMALLCAP_250 | 130 | 11 | `EXCLUDED_INSUFFICIENT_DISCOVERY_HISTORY` | `ONLY_11_SESSIONS_LT_25_REQUIRED` |
| `VOGL` | `EQ` | NIFTY_SMALLCAP_250 | 130 | 11 | `EXCLUDED_INSUFFICIENT_DISCOVERY_HISTORY` | `ONLY_11_SESSIONS_LT_25_REQUIRED` |

Full 501-row matrix persisted in `CANONICAL_10_INDEX_RECONCILIATION.json`.

---

## 4. Data Splits & Matched-Horizon `1D–5D` Random-Entry CNC Placebo Benchmarks

- **Discovery Window (In-Sample + Walk-Forward):** `2023-11-10 .. 2026-06-30`
- **Sealed Holdout Window (Zero Uses, Never Touched):** `2026-07-01 .. 2026-12-18` (`used_count = 0`, `voided = False`)
- **Future Pre-2023 History Boundary (Pre-Committed Protocol):** If historical data prior to `2023-11-10` is ingested later, `2006..2023-11-09` will serve as clean out-of-sample replication for the 3 frozen specs before any new discovery, while `2026-07-01..2026-12-18` stays permanently sealed.

Because the 2023–26 NSE discovery universe carries positive drift (bull market + 11 missing delisted survivors), **raw return vs `0%` is misleading**. Every Phase E1 feature, strategy, and combination reports exact **Excess vs Matched-Horizon Random-Entry Placebo**:

| Horizon | Placebo Trades | Gross / Trade | Zerodha CNC Net / Trade | Zerodha Avg Cost | Upstox CNC Net / Trade | Upstox Avg Cost |
|---|---:|---:|---:|---:|---:|---:|
| `1D` | 3232 | -0.117% | -1.059% | 0.943% | -3.484% | 3.284% |
| `2D` | 1805 | -0.183% | -0.793% | 0.610% | -2.144% | 1.965% |
| `3D` | 1218 | -0.030% | -0.574% | 0.544% | -0.879% | 0.853% |
| `4D` | 916 | +0.019% | -0.522% | 0.541% | -0.765% | 0.781% |
| `5D` | 735 | +0.414% | -0.100% | 0.515% | -0.258% | 0.672% |
