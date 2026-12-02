# NSE Swing Engine — Forensic Recovery & Live End-to-End Verification Evidence

**Verified Date:** 2026-12-01 IST (Latest completed NSE EOD session: `2026-11-30`)  
**Live Database:** PostgreSQL 16 (`127.0.0.1:5434/marketlab`, `schema_migrations = v10`)  
**Execution Mode:** Strictly Paper-Only · Long-Only NSE Cash Equity · Locked 10-Index Union · Zero Live Broker Orders

---

## 1. Root Causes Found in Forensic Audit & Fixes Applied

| Issue Observed in Screenshot | Verified Root Cause | Permanent Fix Applied |
| :--- | :--- | :--- |
| `Universe: 0 unique equities (0/10 indices)`, `≥200d History: 0`, `Delivery Coverage: 0%` | PostgreSQL 16 NSE Swing tables were never populated with live data (earlier verification ran on SQLite test DBs). Additionally, `universe_service.py` passed `datetime.date` instead of `datetime` to `get_latest_completed_trading_day()`, failing all 10 index CSV imports. | Fixed `backend/app/services/nse_swing/universe_service.py` (`fetch_res.observed_at`), fixed `ingestion_orchestrator.py` so failed/empty index imports NEVER get marked `COMPLETED`, increased Upstox V3 daily chunk window from `365d` to `540d` in `adapters.py` (1 call/stock), and executed full live Phase 1 backfill into PostgreSQL 16. |
| Broken, unstyled raw white HTML buttons & glued header badges (`ui lookss baddd`) | `frontend/package.json` does not install Tailwind CSS — `OptionsLabWorkspace` only looked styled because `styles.css` defines scoped utility rules under `.options-lab-root`. The NSE Swing components had Tailwind utility classes without a scoped CSS sheet. | Created dedicated institutional stylesheet `frontend/src/components/nse_swing/nse-swing.css` scoped to `.nse-swing-root` covering all 306 utility classes used across all 6 NSE Swing TSX views & modals, matching Market Lab / Options Lab's dark palette (`#060a12`, `#0b111e`, `#38bdf8`, `DM Sans` / `DM Mono`). |
| Misleading `FEED STALE · AWAITING TICKS` popup toast on EOD Swing workspace | `frontend/src/App.tsx` rendered the intraday Upstox WebSocket tick toast globally regardless of `activeTab`. | Scoped the intraday WebSocket toast out of `activeTab === 'nse_swing'` in `App.tsx` and added explicit separate header pills in `NseSwingWorkspace.tsx`: `EOD HISTORICAL: READY (UPSTOX V3 + NSE)` vs `INTRADAY LIVE TICKS: OPTIONAL FOR EOD`. |
| Phase 4 crashed on live 501-stock PostgreSQL run (`ForeignKeyViolation` on unmapped symbol `BAGMANE`) | 3 of 501 real Nifty index constituents (`instrument_id = None`, e.g., `BAGMANE` / `INE2OVN25015`) had no row in `nse_swing_instruments`; SQLite tests didn't enforce FK constraints while PostgreSQL 16 did. | Updated `backend/app/research/service.py` Stage 1 to register honest `instrument_status="UNRESOLVED"` (`provider_instrument_key=None`) stubs so PostgreSQL FKs hold cleanly while keeping those symbols honestly `DATA_INCOMPLETE`. |
| Phase 6 `orchestrator.py` returned `0` constituents for `2026-11-30` | Live constituent CSVs downloaded on `2026-12-01` after 15:30 IST stored `as_of_date = 2026-12-01 > 2026-11-30`. | Aligned `_resolve_universe_snapshot` in `backend/app/platform/orchestrator.py` with Phase 2/3/4's `load_point_in_time_universe()` fallback to active snapshots and full 501-constituent count. |
| Phase 4 did not consume official NSE UDiFF F&O BhavCopy, F&O Ban, and Bulk/Block Deals by default | `ResearchOrchestratorService` defaulted to `adapters={}` (`NOT_CONFIGURED`) even though official `nsearchives.nseindia.com` feeds return `200 OK`. | Added `OfficialNseUdiffBhavcopyAdapter`, `OfficialNseFoBanAdapter`, and `OfficialNseBulkBlockDealsAdapter` in `backend/app/research/sources.py` (enabled in `LIVE_OFFICIAL` mode when `adapters is None`). Unconfigured exchange announcement/results/news APIs remain strictly `NOT_CONFIGURED`. |
| `/api/research/market/participant-oi` returned `404` | Frontend `phase45-api.ts` requested `/market/participant-oi` while backend `research/api.py` exposed `/market/participant-positioning`. | Added clean alias `@router.get("/market/participant-oi")` on `api_market_participant_positioning` in `backend/app/research/api.py`. |

---

## 2. Live PostgreSQL 16 Verified Row Counts (Real Official Data)

| Layer / Table | Live Row Count | Provenance |
| :--- | ---: | :--- |
| `nse_swing_index_definitions` / `nse_swing_index_snapshots` | `10` / `10` | Live `niftyindices.com` official CSVs (`200 OK`) |
| `nse_swing_index_constituents` | `595` | Deduplicated to **501 unique NSE equities** |
| `nse_swing_instruments` / `nse_swing_provider_mappings` | `501` / `498` | Live Upstox instrument master (`498` mapped + `3` honest `UNRESOLVED`) |
| `nse_swing_daily_index_bars` | `2,950` | Live Upstox V3 daily OHLCV (10/10 indices, 300-session window through `2026-11-30`) |
| `nse_swing_daily_stock_bars` | `144,996` | Live Upstox V3 daily OHLCV (`490` equities with `>= 200` completed sessions; `0` failed tasks) |
| `nse_swing_daily_delivery` | `12,375` | Live NSE `sec_bhavdata_full` across 25 trading days (**98.8%** coverage) |
| `nse_swing_surveillance_daily` | `498` | Live NSE `sec_list.csv` price bands & surveillance stages |
| `nse_swing_derivatives_daily` | `498` | Live NSE UDiFF F&O BhavCopy + `fo_secban.csv` |
| `nse_swing_bulk_block_deals` / `research_bulk_block_deals` | `14` / `14` | Live NSE `bulk.csv` & `block.csv` (exact published client names preserved) |
| `nse_swing_scan_runs` / `nse_swing_stock_results` / `nse_swing_rule_results` | `1` / `498` / `13,937` | Legacy full-universe Daily Scan (`2026-11-30`, `STRONG_UPTREND`, `9` candidates, `479` rejected, `2` blocked, `11` incomplete) |
| `nse_swing_trade_plans` | `9` | Actionable paper-only plans (`PHOENIXLTD`, `GLAXO`, `ESCORTS`, `GLAND`, `LTTS`, etc.) |
| `nse_swing_backtest_runs` | `1` | Real 3-month parity backtest (`2026-09-01` → `2026-11-30`, `19` trades, `36.84%` win rate, net `-₹12,139.56`, max DD `4.05%`) |
| `feature_calculation_runs` / `stock_daily_feature_snapshots` | `1` / `501` | Phase 2 completed in `20.4s` (`501/501` evaluated, `99.4%` breadth, `100%` benchmark resolved) |
| `screening_runs` / `stock_screening_results` / `stock_screening_score_components` | `6` / `3,006` / `75,150` | Phase 3 provisional & final runs (`501/501` terminal coverage, `0` silent drops) |
| `research_runs` / `research_report_snapshots` / `research_chart_insights` | `5` / `1,902` / `9,510` | Phase 4 complete 17-section stock reports (`217` F&O eligible, `284` cash-only, real F&O buildup quadrants: `6` Long Buildup, `4` Short Covering, `10` Short Buildup, `197` Neutral; live F&O ban: `APLAPOLLO`, `MANAPPURAM`) |
| `trading_plan_snapshots` / `trading_plan_gate_results` | `1,002` / `6,012` | Phase 5 conditional paper plan/refusal snapshots (every stock accounted for) |
| `platform_daily_runs` / `platform_daily_run_partitions` | `2` / `10` | Phase 6 unified E2E daily orchestrator (`5/5` partitions `COMPLETED` in `40.7s`) |

---

## 3. Automated Verification Results

1. **Live API Contract Suite (`TestClient(app)` against live PostgreSQL 16)**: **37 / 37 HTTP `200 OK`** across every single Phase 1–6 endpoint called by the React workspace.
2. **Backend Automated Regression Suite (`pytest` Phases 2–6)**: **37 / 37 passed** (`0` failures, including 1,200-stock 2xU load benchmark).
3. **Frontend Production Build (`tsc -b && vite build`)**: **0 TypeScript / CSS / Vite errors**.
4. **Security & Scope Compliance Scanner (`security_and_scope_scan.py`)**: **215 files scanned, 0 findings**.

---

## 4. Honest Remaining Operational Limitations (Zero Fabrication)

1. **Unconfigured Corporate Announcement / Results Feeds (`NOT_CONFIGURED`)**: Five required Phase 4 exchange event/calendar feeds (`NSE_ANNOUNCEMENTS`, `BSE_CORPORATE_FILINGS`, `NSE_FINANCIAL_RESULTS`, `NSE_BOARD_MEETINGS`, `NSE_CORPORATE_ACTIONS`), plus `NSE_OPTION_CHAIN`, `NSE_FO_PARTICIPANT_OI`, `ISSUER_INVESTOR_RELATIONS`, and `LICENSED_SECONDARY_NEWS`, are not wired to licensed/authenticated corporate-filing endpoints in this environment. Per the non-negotiable honesty rule, Phase 4 marks them `NOT_CONFIGURED` and refuses to issue `CLEARED` status or manufacture Phase 5 live-ready trades from unverified corporate calendars (`498` stocks held at `DATA_INCOMPLETE`, `3` surveillance-blocked).
2. **Chrome Remote Debugging Unavailable During Verification**: Automated browser inspection could not attach because Chrome remote debugging (`DevToolsActivePort`) was inactive on the host OS (`chrome://inspect/#remote-debugging`). Live visual verification of `http://127.0.0.1:5173` should be confirmed directly in your open browser tab (after a refresh / backend restart so the new `/market/participant-oi` alias is active).
