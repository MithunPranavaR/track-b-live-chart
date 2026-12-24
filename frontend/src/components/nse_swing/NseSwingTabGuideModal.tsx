import React, { useState } from 'react';
import { BookOpen, X, Compass, CheckCircle2, AlertTriangle, Layers, ArrowRight, HelpCircle, ShieldAlert } from 'lucide-react';

export type NseSwingTabKey =
  | 'dashboard'
  | 'phase23'
  | 'phase4_research'
  | 'phase5_paper'
  | 'phase6_hub'
  | 'ledger'
  | 'rejections'
  | 'plans_paper'
  | 'ingestion'
  | 'backtest'
  | 'my_workspace'
  | 'multibagger';

export interface TabGuideSpec {
  key: NseSwingTabKey;
  tabNumber: number;
  title: string;
  subtitle: string;
  purpose: string;
  metrics: Array<{ name: string; meaning: string }>;
  calculations: string[];
  dataSourcesAndFreshness: string[];
  statusesAndBadges: Array<{ badge: string; tone: 'green' | 'amber' | 'red' | 'sky' | 'slate'; meaning: string }>;
  filtersAndActions: string[];
  buttonBehaviors: Array<{ button: string; effect: string; writesOrNetwork: 'READ_ONLY' | 'DB_AND_API' | 'PAPER_SIM' }>;
  passVsFail: { pass: string[]; fail: string[] };
  whatToDoNext: string;
  limitationsAndTroubleshooting: string[];
}

export const TAB_GUIDES: Record<NseSwingTabKey, TabGuideSpec> = {
  dashboard: {
    key: 'dashboard',
    tabNumber: 1,
    title: 'Dashboard',
    subtitle: 'Market regime, 10-index leadership & qualified setups at a glance',
    purpose:
      'Summarizes the latest canonical EOD scan across the 501-constituent 10-index NSE union: overall Nifty market regime, selected-universe breadth, 10-index leadership heatmap, top cleared/provisional candidates, pre-breakout watchlist, and exact exclusion counts.',
    metrics: [
      { name: 'Scan Date & Run ID', meaning: 'Exact NSE trading session evaluated and immutable scan UUID flowing across Dashboard, Ledger, Rejections, and Insight Reports.' },
      { name: 'Universe Reconciled (501 / 501)', meaning: 'Every unique security in the 10 configured Nifty indices receives exactly one persisted terminal outcome — zero silent omissions.' },
      { name: 'Market Regime (NO VIX)', meaning: 'Deterministic 0–10 market score (STRONG_UPTREND, BROAD_RECOVERY, SIDEWAYS_MIXED, WEAK_MARKET) computed from Nifty trend, breadth, and participation without India VIX.' },
      { name: 'Selected-Universe Breadth', meaning: '% of valid constituents above 20 EMA, Advance/Decline ratio, 20D/52W highs, and equal-weight 5D return strictly inside the 10-index universe.' },
      { name: 'Cleared vs Provisional Candidates', meaning: 'Cleared plans require ALL technical, risk, and 5/5 corporate event feeds. Provisional setups pass technicals but are held back while BSE_CORPORATE_FILINGS is NOT_CONFIGURED.' },
      { name: 'Engine Said No', meaning: 'Count of securities actively rejected, blocked, or held incomplete because mandatory eligibility, setup, or risk gates failed.' },
    ],
    calculations: [
      'Market Regime Score (10 pts): Nifty 50 close vs 20/50 EMA, 20 EMA slope, % universe > 20 EMA, Advance/Decline participation, and sector breadth.',
      '10-Index Leadership Rank: Ranks all 4 broad indices and 6 sector indices by 5D Relative Strength vs Nifty 50 and internal constituent participation (BROAD vs MIXED vs CONCENTRATED).',
      'EOD Freshness: Compares latest complete data date (min of stock bars, index bars, NSE delivery) and latest scan date against NSE exchange calendar expected completed session (15:45 IST cutoff).',
    ],
    dataSourcesAndFreshness: [
      'Upstox V3 Historical Candles (1d) — official NSE_EQ & NSE_INDEX OHLCV with dual-series SPOS demerger adjustments.',
      'Official Nifty Indices CSVs — 10 configured index constituent snapshots with SHA-256 verification.',
      'Official NSE sec_bhavdata_full CSV — daily deliverable quantity and delivery %.',
      'Honest Disclosure: 4/5 NSE corporate feeds are LIVE COMPLETE; BSE_CORPORATE_FILINGS remains NOT_CONFIGURED (external HTTP 403 WAF), so technically qualified setups stay PROVISIONAL_CANDIDATE with 0 cleared plans.',
    ],
    statusesAndBadges: [
      { badge: 'EOD CURRENT', tone: 'green', meaning: 'Both market data and daily scan match the latest completed NSE trading session.' },
      { badge: 'PARTIAL (100%)', tone: 'amber', meaning: '100% of 501 constituents received terminal outcomes, while a subset has genuine <200d listing history or BSE feed is unconfigured.' },
      { badge: 'PROVISIONAL_CANDIDATE', tone: 'amber', meaning: 'Passed all technical, liquidity, volume, and risk rules, but withheld from cleared plans pending corporate clearance.' },
      { badge: 'BLOCKED / REJECTED', tone: 'red', meaning: 'Hard eligibility, asset-class (e.g. RR REIT), surveillance, or setup rule failed — engine explicitly said NO.' },
    ],
    filtersAndActions: [
      'Historical Scan Selector (top bar): Switch between any persisted historical scan date/run ID to reproduce exact point-in-time dashboard & ledger outcomes.',
      'Click any candidate card to open its full Section 9 Stock-Specific Insight Report.',
    ],
    buttonBehaviors: [
      { button: 'Refresh (Icon)', effect: 'Re-fetches latest persisted summaries from FastAPI & PostgreSQL.', writesOrNetwork: 'READ_ONLY' },
      { button: 'Run Daily Scan', effect: 'Executes a synchronous 501-stock deterministic EOD scan in PostgreSQL for the latest available EOD data session and refreshes all dashboard counters.', writesOrNetwork: 'DB_AND_API' },
      { button: 'Scan Picker', effect: 'Loads an immutable historical scan snapshot into Dashboard, Stock Ledger, Exclusions, and Insight Reports without altering the database.', writesOrNetwork: 'READ_ONLY' },
    ],
    passVsFail: {
      pass: ['Market regime permits new long swing entries (not RISK_OFF_BLOCK).', 'Stock passes all hard gates, confirmed breakout, volume/delivery confirmation, >=1.5R net reward, AND verified corporate clearance.'],
      fail: ['Any mandatory ELIG-*, SETUP-*, or RISK-* gate fails.', 'Mandatory corporate event clearance (ELIG-009) is incomplete — strictly held at PROVISIONAL_CANDIDATE (0 fabricated plans).'],
    },
    whatToDoNext: 'After confirming market leadership here, open Stock Ledger or Screener to inspect top-scoring setups and individual Insight Reports.',
    limitationsAndTroubleshooting: [
      '0 Cleared Plans is a valid, disciplined outcome when market conditions are choppy or BSE_CORPORATE_FILINGS is unconfigured.',
      'If EOD data is behind the expected session, open Data & Universe and run Daily Incremental ingestion before re-running the scan.',
    ],
  },
  phase23: {
    key: 'phase23',
    tabNumber: 2,
    title: 'Screener',
    subtitle: 'Deterministic 100-point stock discovery, hard eligibility gates & ranking',
    purpose:
      'Evaluates every constituent across the 10-index universe using the frozen Phase 2 feature engine and Phase 3 eligibility + 100-point ranking model, clearly distinguishing provisional technical scores from final post-research clearance.',
    metrics: [
      { name: 'Market Condition (10 pts)', meaning: 'Nifty 50 trend alignment, 20 EMA slope, and selected-universe breadth.' },
      { name: 'Sector / Peer Strength (15 pts)', meaning: 'Primary sector index or synthetic peer-basket 5D RS & breadth (capped at 8/15 when broad parent proxy is used).' },
      { name: 'Individual Relative Strength (15 pts)', meaning: '5D & 10D excess return vs Nifty 50 and primary sector/peer benchmark.' },
      { name: 'Trend & Breakout Setup (25 pts)', meaning: 'Confirmed daily breakout (20D/50D/52W/Range), close > rising 20 EMA, 20 > 50 EMA, HH/HL structure, and strong close-in-range.' },
      { name: 'Volume & Delivery (15 pts)', meaning: 'Breakout volume expansion vs prior 20D average (excluding today), OBV trend, and official NSE delivery % vs own 20D median.' },
      { name: 'Liquidity & Risk (10 pts)', meaning: '20D median traded value >= ₹5 Cr, structural stop within 0.35%–2.50%, and post-cost realistic reward >= 1.50R.' },
      { name: 'Catalysts & Positioning (10 pts)', meaning: 'Verified corporate event safety, F&O positioning (redistributed fairly for non-F&O cash stocks), and verified bulk/block deals.' },
    ],
    calculations: [
      'Fixed 100-Point Sum: 10 + 15 + 15 + 25 + 15 + 10 + 10 = 100.0 exact points; unavailable data NEVER earns unearned points.',
      'Provisional vs Final Scoring: Before Phase 4 completes, technical score (/90) is shown separately from final post-research clearance.',
      'Strict Indicator Warm-up: 20 EMA >= 20 sessions, 50 EMA >= 50, 200 SMA >= 200, and 252-session (52W) high strictly requires >= 253 observations (t-252..t-1).',
    ],
    dataSourcesAndFreshness: [
      'Reads persisted Phase 2 StockDailyFeatureSnapshot and Phase 3 StockScreeningResult tables from PostgreSQL.',
      'All indicators use SPOS-adjusted historical series (`adjusted_*`) to prevent demerger distortions, while executable prices remain raw OHLC.',
    ],
    statusesAndBadges: [
      { badge: 'TRADE_CANDIDATE', tone: 'green', meaning: 'Passed every hard gate, setup rule, risk gate, and Phase 4 corporate clearance.' },
      { badge: 'WATCHLIST', tone: 'sky', meaning: 'Strong trend/RS setup awaiting confirmed breakout or pending dual-exchange corporate clearance.' },
      { badge: 'REJECTED', tone: 'red', meaning: 'Failed one or more quantitative setup, liquidity, or reward/risk thresholds.' },
      { badge: 'BLOCKED', tone: 'red', meaning: 'Blocked by hard eligibility (e.g., NSE Series RR REIT), surveillance (ASM/GSM), or corporate event blackout.' },
      { badge: 'DATA_INCOMPLETE', tone: 'slate', meaning: 'Insufficient genuine listing history (<200 sessions) or missing required session bars.' },
    ],
    filtersAndActions: [
      'Filter by terminal state, index membership, minimum score, or search by symbol.',
      'Inspect exact gate-by-gate measurements and 100-point component breakdown.',
    ],
    buttonBehaviors: [
      { button: 'Refresh', effect: 'Reloads latest persisted Phase 2–3 screening snapshot from `/api/screening/*`.', writesOrNetwork: 'READ_ONLY' },
      { button: 'State / Index Filter', effect: 'Filters displayed rows client/server-side without modifying database records.', writesOrNetwork: 'READ_ONLY' },
    ],
    passVsFail: {
      pass: ['Member of the 10 configured indices, mainboard EQ/BE series, >= 200 completed daily sessions, >= ₹5 Cr 20D median turnover, confirmed daily breakout with volume & rising 20 EMA, structural stop 0.35%–2.50%, realistic net >= 1.50R.'],
      fail: ['Non-EQ REIT series (RR), <200 sessions, below ₹5 Cr turnover, unconfirmed breakout, close below 20 EMA, or overhead resistance capping net reward < 1.50R.'],
    },
    whatToDoNext: 'Shortlist top technical names here to investigate further — NEVER treat a high screening score as an automatic buy signal. Proceed to Phase 4 Research & Catalysts and All-Stock Insight Reports.',
    limitationsAndTroubleshooting: [
      'The 100-point score is a deterministic ranking heuristic, NOT a calibrated win probability.',
      'No ATR, no pullback entries, and no candlestick pattern rules are used anywhere in Phase 2–3.',
    ],
  },
  phase4_research: {
    key: 'phase4_research',
    tabNumber: 3,
    title: 'Catalysts & News',
    subtitle: 'Corporate filings, event blackouts, F&O positioning, deals & surveillance',
    purpose:
      'Investigates WHY a stock may move and whether an upcoming corporate event, board meeting, earnings blackout, or surveillance restriction makes a 1–5 session swing trade unsafe.',
    metrics: [
      { name: 'Source Health Matrix (13 Feeds)', meaning: 'Displays live COMPLETE vs NOT_CONFIGURED status per exchange feed (NSE Announcements, Board Meetings, Results, Corporate Actions, F&O UDiFF, F&O Ban, Deals, Surveillance, Participant OI, BSE Filings).' },
      { name: 'Clearance Verdict', meaning: 'CLEAR (all mandatory feeds verified, zero blackouts), BLOCKED (event blackout or surveillance block), or PROVISIONAL_PENDING_RESEARCH (missing mandatory feed).' },
      { name: 'F&O Positioning vs Market-Wide FII', meaning: 'Stock-specific NSE F&O futures OI/basis applies ONLY to F&O stocks; market-wide FII participant stats are macro context ONLY and NEVER attributed as individual stock ownership.' },
    ],
    calculations: [
      'Mandatory Corporate Clearance requires all 5 exchange filing feeds; missing feeds NEVER default to safe or earn points.',
      'Event Blackout Window blocks new entries immediately ahead of unannounced quarterly financial results or adverse corporate actions.',
      'Non-F&O cash stocks receive neutral F&O handling without penalty via documented weight redistribution.',
    ],
    dataSourcesAndFreshness: [
      'Live Tier-A1 Official NSE Feeds (COMPLETE): NSE Announcements, NSE Board Meetings, NSE Financial Results, NSE Corporate Actions, NSE F&O UDiFF BhavCopy, NSE F&O Ban, NSE Surveillance/Price Bands, NSE Participant OI.',
      'Explicit Unconfigured Blocker: BSE_CORPORATE_FILINGS (api.bseindia.com returns external HTTP 403 WAF — kept strictly NOT_CONFIGURED, never bypassed or faked).',
    ],
    statusesAndBadges: [
      { badge: 'COMPLETE', tone: 'green', meaning: 'Official exchange feed fetched, checksummed, and persisted for the active session.' },
      { badge: 'NOT_CONFIGURED', tone: 'amber', meaning: 'External source unavailable/blocked; engine refuses to clear trade plans blindly.' },
      { badge: 'F&O BAN', tone: 'amber', meaning: 'Derivatives MWPL restriction — informational warning, does NOT automatically forbid cash-equity delivery.' },
      { badge: 'ASM / GSM', tone: 'red', meaning: 'Exchange surveillance restriction triggering hard eligibility/risk review or block.' },
    ],
    filtersAndActions: [
      'Inspect per-source fetch run timestamps, record counts, and stock-level Phase 4 research snapshots.',
      'Filter by clearance status or search any of the 501 constituents.',
    ],
    buttonBehaviors: [
      { button: 'Refresh', effect: 'Reloads latest Phase 4 source health and stock research records from `/api/research/*`.', writesOrNetwork: 'READ_ONLY' },
      { button: 'Inspect Stock Research', effect: 'Opens persisted corporate filings, deals, surveillance, and F&O positioning for that security.', writesOrNetwork: 'READ_ONLY' },
    ],
    passVsFail: {
      pass: ['All mandatory corporate feeds COMPLETE, zero imminent earnings/board-meeting blackouts, and clean surveillance status.'],
      fail: ['Imminent results/corporate-action blackout, severe surveillance block, or any mandatory filing source NOT_CONFIGURED (holds setup at PROVISIONAL).'],
    },
    whatToDoNext: 'Once corporate catalyst risk is understood, inspect Phase 5 Paper Plans to verify whether any fully cleared conditional trade plans were authorized.',
    limitationsAndTroubleshooting: [
      'Because BSE_CORPORATE_FILINGS is blocked by external HTTP 403 WAF, Phase 4 currently finishes as PARTIAL (8/13 live NSE feeds complete) and intentionally holds provisional setups from creating live paper plans.',
    ],
  },
  phase5_paper: {
    key: 'phase5_paper',
    tabNumber: 4,
    title: 'Paper Trading',
    subtitle: 'Conditional ORB + VWAP entries, structural stops, statutory costs & paper simulation',
    purpose:
      'Converts ONLY fully cleared Phase 3+4 candidates into next-session conditional paper trade plans with exact structural stops, post-cost 1.5R/2.0R targets, integer position sizing, portfolio risk caps, and 5-session exit rules.',
    metrics: [
      { name: 'Cost Schedule Badge', meaning: 'Displays VERIFIED_STATUTORY_COSTS (nse-delivery-verified-2026-v2): exact Upstox/NSE delivery brokerage, STT, NSE Txn, IPFT, SEBI, stamp duty, DP charges, and 18% GST.' },
      { name: 'Paper Equity & Cash Reserve (>=25%)', meaning: 'Tracks simulated reference capital (default ₹3,00,000), enforcing >=25% unencumbered cash reserve and <=75% deployed.' },
      { name: 'Open Risk (<=1.00%) & Concurrent Slots (0/3)', meaning: 'Hard portfolio limits: max 0.35% planned risk per trade (0.50% hard cap), max 1.00% aggregate open risk, max 3 concurrent positions.' },
      { name: 'Refusal Status Pills', meaning: 'Audits all 501 constituents with exact upstream refusal semantics: REJECTED_UPSTREAM, PROVISIONAL_PENDING_RESEARCH, BLOCKED_UPSTREAM, NO_TRADE_DATA.' },
    ],
    calculations: [
      'Entry Confirmation: Completed 15-minute bar closing above max(09:15–09:30 ORH + tick, breakout_level + tick) AND above session cumulative VWAP with STOD_RVOL >= 1.20x before 14:30 IST.',
      'No-Chase Rules: Skips if opening gap > 3.0% or trigger chase > 2.0% above breakout level.',
      'Structural Stop (NO ATR): Below 09:15–09:30 ORL or breakout invalidation level, bounded strictly between 0.35% and 2.50% stop distance.',
      'Fixed-Point Post-Cost Targets: Solves exact T1 = net 1.50R and T2 = net 2.00R AFTER full round-trip statutory charges and slippage; rejects if overhead resistance caps net reward < 1.50R.',
      '5-Trading-Session Exit Limit: Every position must close by Session 5 (NSE trading days, not calendar days) if stop, target, or daily failed-breakout exit has not triggered earlier.',
    ],
    dataSourcesAndFreshness: [
      'Reads canonical Phase 3/4 run snapshots and verified effective-dated cost schedule `nse-delivery-verified-2026-v2` from PostgreSQL.',
      'Zero broker execution APIs exist anywhere in the codebase — 100% paper simulation.',
    ],
    statusesAndBadges: [
      { badge: 'VERIFIED_STATUTORY_COSTS', tone: 'green', meaning: 'Effective-dated NSE equity delivery tariff verified; slippage explicitly modelled.' },
      { badge: 'WAITING_FOR_SESSION', tone: 'sky', meaning: 'Fully cleared plan awaiting next NSE 09:15–14:30 IST confirmation window.' },
      { badge: 'PROVISIONAL_PENDING_RESEARCH', tone: 'amber', meaning: 'Refused plan creation because upstream Phase 4 clearance is provisional/incomplete.' },
      { badge: 'REJECTED_UPSTREAM / BLOCKED_UPSTREAM', tone: 'red', meaning: 'Refused plan creation because security failed Phase 3 screening or hard eligibility.' },
      { badge: 'NO_TRADE_DATA', tone: 'slate', meaning: 'Refused plan creation due to insufficient history (<200 sessions) or missing bars.' },
    ],
    filtersAndActions: [
      'Switch between Daily Conditional Trade Plans, Open Paper Positions, and Immutable Paper Trade Journal.',
      'Filter plans by Plan Status or any of the 10 Nifty indices.',
    ],
    buttonBehaviors: [
      { button: 'Refresh', effect: 'Reloads canonical Phase 5 plans, portfolio equity, and cost schedule from `/api/trading/*`.', writesOrNetwork: 'READ_ONLY' },
      { button: 'Pause / Mode Control', effect: 'Toggles the paper monitor kill-switch (RUNNING / PAUSED) in PostgreSQL without placing any real orders.', writesOrNetwork: 'PAPER_SIM' },
    ],
    passVsFail: {
      pass: ['Upstream Phase 3+4 fully cleared, structural stop 0.35%–2.50%, realistic net >=1.50R after costs, integer qty >=1 within all 5 sizing caps, and open portfolio risk <=1.00%.'],
      fail: ['Any provisional/incomplete upstream state, stop out of bounds, resistance capping reward <1.50R, or 3/3 portfolio slots full.'],
    },
    whatToDoNext: 'Review any cleared plans (or verify refusal reasons when 0 plans cleared), then check Phase 6 Backtests & Audit to evaluate multi-year historical edge before ever trusting a setup.',
    limitationsAndTroubleshooting: [
      'Paper-only simulation: zero real orders, zero broker keys for order placement, and zero averaging down.',
      'Slippage is a modelled basis-point assumption (10 bps default; tested across 5–35 bps in Phase 6 / Calibration Lab).',
    ],
  },
  phase6_hub: {
    key: 'phase6_hub',
    tabNumber: 5,
    title: 'System & Audit',
    subtitle: 'Daily orchestration lineage, coverage vs completeness & release verification',
    purpose:
      'Provides operator-grade observability across every orchestrated Phase 1–5 daily pipeline run, separating Terminal Coverage (501/501 evaluated) from Data Completeness (e.g., 490/501 >=200d EOD), plus config manifests and system health.',
    metrics: [
      { name: 'Terminal Coverage (100% · 501/501)', meaning: 'Percentage of the 501 unique universe securities that reached an explicit persisted terminal outcome.' },
      { name: 'Data Completeness (e.g. 97.8% · 490/501 EOD)', meaning: 'Percentage of securities with complete >=200-session EOD history — kept strictly separate from terminal coverage so incomplete listings are never disguised.' },
      { name: 'Config Manifest Hash', meaning: 'Immutable SHA-256 hash across all 6 YAML configuration files (Phases 1–6) guaranteeing reproducibility.' },
      { name: 'Cand / Watch / Rej / Blk / Inc', meaning: 'Exact terminal state partition summing to 501 for each orchestrated daily run.' },
    ],
    calculations: [
      'Terminal Coverage % = terminal_security_count / expected_unique_securities * 100.',
      'Data Completeness % = data_complete_security_count / expected_unique_securities * 100.',
      'Run Status is NEVER labelled COMPLETED if any mandatory Phase 4 source is partial/unconfigured (labelled PARTIALLY_COMPLETE honestly).',
    ],
    dataSourcesAndFreshness: [
      'Reads `platform_daily_runs`, `platform_daily_run_partitions`, `platform_system_alerts`, and 6-file YAML manifest from `/api/v1/*`.',
    ],
    statusesAndBadges: [
      { badge: 'PARTIALLY_COMPLETE', tone: 'amber', meaning: 'All 5 pipeline partitions executed and 501/501 stocks finished, with explicit warning for unconfigured BSE feed or <200d listings.' },
      { badge: 'DB Ready: true · Pipeline Ready: true', tone: 'green', meaning: 'PostgreSQL 16 connected, migrations current, and all 6 YAML configs verified.' },
    ],
    filtersAndActions: [
      'Switch across Scan History, Backtests & Walk-Forward, Data & System Health, and Config & Audit sub-views.',
      'Export run CSVs or inspect per-phase watermark IDs (P3, P4, P5).',
    ],
    buttonBehaviors: [
      { button: 'Refresh', effect: 'Reloads `/api/v1/scans`, `/api/v1/system/health`, and config manifest from PostgreSQL.', writesOrNetwork: 'READ_ONLY' },
      { button: 'CSV', effect: 'Downloads the full 501-row persisted CSV export for that exact run ID.', writesOrNetwork: 'READ_ONLY' },
      { button: 'Retry', effect: 'Triggers a fresh orchestrated Phase 1–5 daily pipeline execution via `POST /api/v1/scans/run`.', writesOrNetwork: 'DB_AND_API' },
    ],
    passVsFail: {
      pass: ['100% terminal coverage (501/501), immutable config manifest hash, DB Ready = true, and zero silent crashes.'],
      fail: ['Database unavailable, missing YAML config, or incomplete terminal ledger (<501/501).'],
    },
    whatToDoNext: 'Verify historical strategy profitability in Calibration Lab (V1 vs V2 vs V3 15m ORB+VWAP) before treating any paper workflow as profitable.',
    limitationsAndTroubleshooting: [
      'Backtest results must be evaluated strictly out-of-sample (untouched 20% holdout); historical point-in-time index constituents remain an external archive limitation.',
    ],
  },
  ledger: {
    key: 'ledger',
    tabNumber: 6,
    title: 'Stock Ledger',
    subtitle: 'Complete persisted insight reports for every constituent in the 10-index universe',
    purpose:
      'Your primary individual stock research workstation. Displays all 501 deduplicated constituents of the 10 indices for any selected scan date/run ID, with search, multi-filter, sorting by RS/momentum/score, and complete stock-level Insight Reports right in place.',
    metrics: [
      { name: 'Total Unique Constituents (501)', meaning: 'Every stock in the 10-index union appears exactly once while retaining ALL of its index memberships (e.g., NIFTY_50 + NIFTY_BANK).' },
      { name: '5D Ret & RS Nifty', meaning: '5-session stock return and excess return vs Nifty 50.' },
      { name: 'Vol / Deliv Ratios', meaning: 'Session volume vs prior 20D avg (excluding today) and official NSE delivery % vs own 20D median.' },
      { name: 'Score (0–100)', meaning: 'Click the score number to expand all 7 category weights inline, or click Insight Report for the full Section 9 research dossier.' },
    ],
    calculations: [
      'Every Insight Report persists exact scan date, run ID, ISIN, series, index memberships, 1D/3D/5D/10D/20D momentum, Nifty & benchmark RS, 9/20/50 EMA, 200 SMA, 252D high (>=253 obs check), OBV, delivery %, F&O positioning, corporate catalysts, surveillance, ALL passed & failed rules, and reconsideration conditions.',
      'Historical Scan Selector lets you load any prior scan run to reproduce exactly what the engine knew on that date.',
    ],
    dataSourcesAndFreshness: [
      'Reads immutable `nse_swing_stock_results`, `nse_swing_rule_results`, and `nse_swing_daily_stock_bars` bound strictly to the selected `run_id`.',
    ],
    statusesAndBadges: [
      { badge: 'TRADE_CANDIDATE / ENTRY_READY', tone: 'green', meaning: 'Cleared every gate and eligible for conditional plan generation.' },
      { badge: 'PROVISIONAL_CANDIDATE', tone: 'amber', meaning: 'Passed all technical/risk gates; awaiting full corporate feed clearance.' },
      { badge: 'REJECTED', tone: 'red', meaning: 'Failed setup, momentum, liquidity, or reward/risk rule — exact threshold gap shown in report.' },
      { badge: 'BLOCKED', tone: 'red', meaning: 'Hard blocked (e.g., NSE Series RR REITs BIRET/BAGMANE/EMBASSY or surveillance restriction).' },
      { badge: 'DATA_INCOMPLETE', tone: 'slate', meaning: 'Genuine <200-session recent listing (e.g., VISL, FRACTAL, HEGRAPHITE) or missing bar.' },
    ],
    filtersAndActions: [
      'Search by symbol or company name; filter by any of the 10 indices, terminal state, breakout setup type, or minimum score.',
      'Sort by Score, 5D Return, 5D RS vs Nifty, Volume Ratio, or Symbol.',
      'Toggle inline Insight Report Drawer or open the Full-Screen Stock Insight Modal for ANY of the 501 stocks.',
    ],
    buttonBehaviors: [
      { button: 'Apply', effect: 'Queries `/api/nse-swing/scans/{run_id}/ledger` with active filters and sort order.', writesOrNetwork: 'READ_ONLY' },
      { button: 'Insight Report', effect: 'Loads `/api/nse-swing/scans/{run_id}/stock/{symbol}` showing all passed/failed rules, 120-session chart, indicators, catalysts, and conditional plan (if cleared).', writesOrNetwork: 'READ_ONLY' },
      { button: 'Export Full CSV', effect: 'Downloads all 501 persisted stock rows for the selected scan run ID.', writesOrNetwork: 'READ_ONLY' },
    ],
    passVsFail: {
      pass: ['Every stock has a persisted report regardless of outcome — zero stocks are dropped or hidden.'],
      fail: ['Stocks failing ELIG/SETUP/RISK rules show exact observed value, required threshold, and specific reconsideration condition.'],
    },
    whatToDoNext: 'Search any stock you care about, open its Insight Report to understand every passed and failed rule, and check Excluded / Rejections to audit systemic failure drivers.',
    limitationsAndTroubleshooting: [
      'A stock with 200–252 daily sessions passes the 200-session eligibility gate, while its 252-session (52W) breakout reference stays honestly marked INSUFFICIENT_HISTORY_252 until >= 253 observations exist.',
    ],
  },
  rejections: {
    key: 'rejections',
    tabNumber: 7,
    title: 'Exclusions',
    subtitle: 'Gate-by-gate explanations, rejection funnel & sensitivity diagnostics',
    purpose:
      'Audits every excluded security (strictly separating Rejected, Blocked, and Data Incomplete stocks from Provisional Candidates and Watchlist setups) with exact observed values, thresholds, and reconsideration criteria.',
    metrics: [
      { name: 'Unique Excluded Securities', meaning: 'Exact count of REJECTED + BLOCKED + DATA_INCOMPLETE + NO_SETUP securities — strictly excludes PROVISIONAL_CANDIDATE and PRE_BREAKOUT_WATCHLIST so it never mirrors the full 501 ledger when provisional setups exist.' },
      { name: 'Rejected / Blocked / Incomplete Breakdown', meaning: 'Separates quantitative rule rejections from hard asset-class/surveillance blocks (e.g., 3 RR REITs) and <200d incomplete listings.' },
      { name: 'Total Failed Rule Evaluations', meaning: 'Sum of individual rule failures across stocks (a single stock can fail 5–10 rules simultaneously; NEVER confused with unique stock count).' },
    ],
    calculations: [
      'Unique Excluded = count(state in {REJECTED, BLOCKED, DATA_INCOMPLETE, NO_SETUP}).',
      'Rule Frequency Chips rank the most common rejection gates (e.g., SETUP-003 breakout, SETUP-005 volume, ELIG-003 <200d history, ELIG-002 RR REIT).',
    ],
    dataSourcesAndFreshness: [
      'Reads `/api/nse-swing/scans/{run_id}/rejections` tied strictly to the selected canonical scan run ID.',
    ],
    statusesAndBadges: [
      { badge: 'REJECTED', tone: 'red', meaning: 'Eligible mainboard equity that did not satisfy breakout, momentum, volume, liquidity, or reward/risk rules.' },
      { badge: 'BLOCKED', tone: 'red', meaning: 'Excluded by hard asset-class scope (RR REIT) or exchange surveillance block.' },
      { badge: 'DATA_INCOMPLETE', tone: 'slate', meaning: 'Insufficient genuine trading sessions (<200) to compute reliable 200-SMA context.' },
    ],
    filtersAndActions: [
      'Filter by Exclusion Category (All Excluded, Rejected Only, Blocked Only, Data Incomplete Only) and click any Rule ID pill to inspect every stock failing that rule.',
      'Click Full Insight on any excluded stock to inspect its complete chart and passed + failed rule table.',
    ],
    buttonBehaviors: [
      { button: 'State / Rule Pill', effect: 'Filters the exclusion ledger via `/api/nse-swing/scans/{run_id}/rejections` without altering DB state.', writesOrNetwork: 'READ_ONLY' },
      { button: 'Export Rejections CSV', effect: 'Downloads CSV of strictly excluded stocks and their exact failure reasons.', writesOrNetwork: 'READ_ONLY' },
    ],
    passVsFail: {
      pass: ['Provisional and Cleared candidates are intentionally omitted from Excluded counts.'],
      fail: ['Every excluded security lists at least one concrete failed rule with measured value, threshold, and reconsideration condition.'],
    },
    whatToDoNext: 'Review top failing rules to confirm the engine is enforcing discipline rather than chasing weak setups, then inspect Cleared Plans.',
    limitationsAndTroubleshooting: [
      'Remember: one stock can fail multiple rules, so Total Failed Rule Evaluations will always be larger than Unique Excluded Securities.',
    ],
  },
  plans_paper: {
    key: 'plans_paper',
    tabNumber: 8,
    title: 'Trade Plans',
    subtitle: 'Fully cleared conditional trade plans & 5-session paper-trading journal',
    purpose:
      'Displays exclusively fully cleared next-session conditional trade plans (never provisional or incomplete setups) and tracks simulated paper positions strictly within the 1–5 NSE trading session holding rule.',
    metrics: [
      { name: 'Prepared Conditional Plans', meaning: 'Only stocks passing EVERY eligibility, setup, structural-stop, post-cost >=1.5R, AND 5/5 corporate event gate appear here. Zero (0) plans is a valid, honest outcome.' },
      { name: 'Open Paper Positions (max 3)', meaning: 'Simulated delivery positions tracked against structural stop, T1 (1.5R), T2 (2.0R), daily failed-breakout exit, and mandatory Session 5 time exit.' },
      { name: 'Realized Paper Net P&L', meaning: 'Cumulative simulated P&L after full statutory delivery charges and slippage.' },
    ],
    calculations: [
      'Lifecycle progression: Provisional Candidate -> Technically Qualified -> Fully Cleared Trade Candidate -> Entry-Ready (15m ORB+VWAP+RVOL) -> Entry Triggered -> Paper Position Open -> Trade Completed (max Session 5 exit).',
      'Holding Period Rule: Strictly 1–5 NSE trading sessions (Session 1 entry, Sessions 2–4 monitor, Session 5 mandatory time exit if still open).',
    ],
    dataSourcesAndFreshness: [
      'Reads `/api/nse-swing/plans` and `/api/nse-swing/paper/trades` scoped strictly to the active scan run.',
      '100% Paper Only — zero live broker execution endpoints.',
    ],
    statusesAndBadges: [
      { badge: 'CONDITIONAL_EOD_PLAN / ENTRY_READY', tone: 'sky', meaning: 'Fully cleared plan awaiting or confirming intraday breakout trigger.' },
      { badge: 'OPEN', tone: 'green', meaning: 'Simulated paper trade currently monitored against stop, targets, and Session 5 limit.' },
      { badge: 'CLOSED', tone: 'slate', meaning: 'Completed paper trade with itemized statutory charges and net realized P&L.' },
    ],
    filtersAndActions: [
      'Adjust Reference Capital (₹1L–₹5L) and Risk/Trade (capped at 0.50%) before generating/simulating plans.',
      'Record simulated Paper Fill on cleared plans or Close Paper position with explicit exit price.',
    ],
    buttonBehaviors: [
      { button: 'Paper Fill', effect: 'Records a simulated paper entry in PostgreSQL with full risk/sizing re-validation — ZERO live broker orders.', writesOrNetwork: 'PAPER_SIM' },
      { button: 'Close Paper', effect: 'Closes an open simulated paper trade in PostgreSQL and calculates full 8-component statutory charges and net P&L.', writesOrNetwork: 'PAPER_SIM' },
    ],
    passVsFail: {
      pass: ['Every mandatory technical, risk, sizing, and dual-exchange corporate event gate passed.'],
      fail: ['Provisional, watchlist, rejected, blocked, or data-incomplete stocks are NEVER permitted to create a cleared plan.'],
    },
    whatToDoNext: 'Monitor any simulated open position across Sessions 1–5 and never extend past Session 5. Audit long-term edge in Calibration Lab.',
    limitationsAndTroubleshooting: [
      'When BSE_CORPORATE_FILINGS is unconfigured, Cleared Plans intentionally stays at 0 rather than fabricating unsafe trades.',
    ],
  },
  ingestion: {
    key: 'ingestion',
    tabNumber: 9,
    title: 'Data & Universe',
    subtitle: '10-index constituent registry, market data ingestion & data-quality lifecycle',
    purpose:
      'Controls and audits the Phase 1 data foundation: official 10-index constituent CSV imports, Upstox instrument master resolution (501/501 including explicit RR REIT handling), durable daily/delivery ingestion runs, and Data Quality event lifecycle tracking.',
    metrics: [
      { name: '10-Index Snapshot Registry', meaning: 'Shows live constituent count, SHA-256 checksum, UTC observation timestamp, and IMPORTED status for all 10 configured Nifty indices.' },
      { name: 'Data Quality Lifecycle', meaning: 'Clearly separates Current Active/Blocking issues, Quarantined provider records (e.g. IDEA 2024-08-30 int32 overflow), and Resolved/Superseded historical audit events.' },
      { name: 'Upstox Rate Limiter', meaning: 'Conservative multi-window token bucket (6/s, 180/m, 750/30m) protecting live charts from HTTP 429 exhaustion.' },
    ],
    calculations: [
      'Deduplicated Union: Merges raw constituent rows across all 10 indices by ISIN while preserving every index membership.',
      'History Insufficiency Diagnostics: Differentiates GENUINE_INSUFFICIENT_LISTING_HISTORY (0 internal session gaps since listing) vs PROVIDER_DATA_MISSING vs INSTRUMENT_MAPPING_ERROR.',
      'Negative Volume Quarantine: Never silently sets negative volumes to 0; quarantines provider bar and recovers verified 64-bit volume from official NSE sec_bhavdata_full CSV.',
    ],
    dataSourcesAndFreshness: [
      'Official Nifty Indices CSVs (10 indices), Upstox Instrument Master JSON, Upstox V3 Historical Candles, and Official NSE sec_bhavdata_full / MTO delivery archives.',
    ],
    statusesAndBadges: [
      { badge: 'ACTIVE / BLOCKING', tone: 'amber', meaning: 'Current unresolved operational condition (e.g. genuinely recent IPO <200d listing history).' },
      { badge: 'QUARANTINED', tone: 'sky', meaning: 'Invalid raw provider bar quarantined for audit provenance while official NSE recovery bar is persisted.' },
      { badge: 'RESOLVED / SUPERSEDED', tone: 'green', meaning: 'Historical issue fixed or replaced by a newer verified ingestion run — retained strictly for audit trail.' },
      { badge: 'CSV verified (251)', tone: 'sky', meaning: 'Official ind_niftysmallcap250list.csv publishes 251 rows (includes 2 RR REITs + 3 BE stocks); SHA-256 verified.' },
    ],
    filtersAndActions: [
      'Toggle Dry-Run to test ingestion validation without mutating active snapshots.',
      'Switch Data Quality filter between Current Unresolved, Quarantined, Historical (Resolved/Superseded), and All Events.',
    ],
    buttonBehaviors: [
      { button: 'Refresh 10 Indices', effect: 'Downloads all 10 official Nifty CSVs from niftyindices.com, validates checksums, and updates active snapshots in PostgreSQL.', writesOrNetwork: 'DB_AND_API' },
      { button: 'Run Daily Incremental', effect: 'Fetches recent EOD bars from Upstox V3 + official NSE delivery CSVs and updates PostgreSQL via background checkpoints.', writesOrNetwork: 'DB_AND_API' },
      { button: 'Run 250-Session Backfill', effect: 'Runs a full multi-year historical Upstox V3 + NSE delivery backfill across all eligible equities in PostgreSQL (heavy external API job).', writesOrNetwork: 'DB_AND_API' },
    ],
    passVsFail: {
      pass: ['10/10 indices IMPORTED, 501/501 resolved (0 unresolved, 3 explicit RR REITs excluded at ELIG-002), PostgreSQL CONNECTED, 0 active ERROR/CRITICAL DQ events.'],
      fail: ['Upstox token expired (HTTP 401/403), PostgreSQL unreachable, or active ERROR/CRITICAL DQ anomalies.'],
    },
    whatToDoNext: 'Once 10/10 indices and latest EOD ingestion show COMPLETED, return to Daily Dashboard and click Run Daily 10-Index Scan.',
    limitationsAndTroubleshooting: [
      'Genuine recent listings (VISL, VOGL, VAML, VEDPOWER, HEGRAPHITE, FRACTAL, CLEANMAX, CMPDI) remain ACTIVE warnings until they accumulate 200 real NSE trading sessions — never lower the 200-session rule to hide them.',
    ],
  },
  backtest: {
    key: 'backtest',
    tabNumber: 10,
    title: 'Backtest Lab',
    subtitle: 'Frozen V1 / V2 / V3 15m ORB+VWAP backtests, walk-forward validation & calibration',
    purpose:
      'Tests whether the frozen long-only breakout+momentum strategy actually demonstrates positive net expectancy after realistic slippage and Indian statutory delivery costs across multi-year history.',
    metrics: [
      { name: 'Model Versions (V1 / V2 / V3)', meaning: 'V1_LEGACY (frozen EOD proxy), V2_POST_COST_RECALC (daily bar + exact post-cost target solver), V3_INTRADAY_15M_ORB_VWAP (genuine 15m Upstox V3 ORH/ORL + cumulative VWAP + STOD_RVOL execution).' },
      { name: 'Expectancy (R) & Profit Factor', meaning: 'Average net R-multiple per trade after all costs and Gross Profit / Gross Loss ratio.' },
      { name: 'Walk-Forward & Untouched 20% Holdout', meaning: 'Chronological out-of-sample split protecting against look-ahead bias and curve fitting.' },
      { name: 'MAE / MFE & Max Drawdown', meaning: 'Average Maximum Adverse/Favorable Excursion in R and peak-to-trough equity drawdown.' },
    ],
    calculations: [
      'Strict Accounting Identity: Pre-Slippage Raw Gross - Execution Slippage - 8-Component Statutory Costs == Final Net P&L (reconciled to paisa precision).',
      'STOP_FIRST Ambiguity Policy: If stop and target both fall inside the same bar, conservative STOP exit is assumed.',
      'Holdout Discipline: The untouched 20% chronological holdout must NEVER be used repeatedly to tune weights or thresholds.',
    ],
    dataSourcesAndFreshness: [
      'Uses PostgreSQL `nse_swing_daily_stock_bars` (dual-series SPOS adjusted for signals, raw OHLC for fills) and `nse_swing_intraday_bars` (316,487 genuine Upstox V3 15m bars across 425 signaled instruments).',
    ],
    statusesAndBadges: [
      { badge: 'INTRADAY_15M_VALIDATED', tone: 'sky', meaning: 'Executed bar-by-bar on genuine Upstox V3 15-minute candles with 09:15–09:30 ORB + VWAP + STOD_RVOL.' },
      { badge: 'DAILY_BAR_APPROXIMATION', tone: 'slate', meaning: 'Daily OHLC proxy unable to verify intraday ORB/VWAP timing.' },
      { badge: 'Experimental Modules [OFF]', tone: 'amber', meaning: 'Gap-Fill and Mean-Reversion remain strictly disabled per scope lock.' },
    ],
    filtersAndActions: [
      'Click any saved backtest run (V3 15m, V2 daily, V1 legacy) to inspect full KPIs, cost breakdown, and walk-forward splits.',
      'Select start date, end date, and target policy (T1 1.5R vs T2 2.0R) to run a new parity test.',
    ],
    buttonBehaviors: [
      { button: 'Saved Backtest Row', effect: 'Loads full persisted backtest report from `/api/nse-swing/backtests/{id}`.', writesOrNetwork: 'READ_ONLY' },
      { button: 'Run Historical Parity Backtest', effect: 'Executes and persists a new historical daily parity backtest in PostgreSQL via `POST /api/nse-swing/backtests/run`.', writesOrNetwork: 'DB_AND_API' },
    ],
    passVsFail: {
      pass: ['Positive net expectancy with 95% bootstrap CI strictly > 0 across full period, out-of-sample holdout, and stressed slippage tiers (5–35 bps).'],
      fail: ['Negative net expectancy or negative holdout (current frozen V1/V2/V3 all show negative net expectancy -> STRICT NO-GO for real capital).'],
    },
    whatToDoNext: 'Use empirical V3 attribution (regime, breakout type, exit reasons) to evaluate strategy limitations honestly before deploying capital.',
    limitationsAndTroubleshooting: [
      'Survivorship bias warning: official historical point-in-time constituent archives are unavailable from niftyindices.com.',
      'Historical 2024–2026 corporate event blackout archives are unavailable in backtests.',
    ],
  },
  my_workspace: {
    key: 'my_workspace',
    tabNumber: 11,
    title: 'My Workspace',
    subtitle: 'Personal 1–5 session watchlist, portfolio tracking, action plan & stop alerts',
    purpose:
      'Manages your personal 5-trading-session watchlist, simulated paper trades and manually recorded external holdings (tracking-only), daily action checklist, and deduplicated stop-loss/target/thesis alerts — with ZERO live broker orders.',
    metrics: [
      { name: 'Session X / 5 NSE Counter', meaning: 'Counts official NSE trading sessions since entry (skipping weekends & holidays). Session 5 triggers mandatory TIME_EXIT_DUE.' },
      { name: 'External vs Paper Separation', meaning: 'MANUALLY_RECORDED_EXTERNAL_HOLDING (tracking-only real-world fills/charges) stays strictly separated from PAPER_POSITION simulations.' },
      { name: 'Daily Portfolio Intelligence (11 Statuses)', meaning: 'Evaluates HOLD_SETUP_INTACT, STOP_APPROACHING, STOP_BREACHED, TARGET_REACHED, NEWS_EVENT_RISK, THESIS_INVALIDATED, TIME_EXIT_DUE, DATA_STALE, etc.' },
      { name: 'STOP_MONITORING_IMPAIRED Banner', meaning: 'Explicitly discloses whenever live intraday feed is unavailable, market is closed, or evaluation runs on EOD close fallback.' },
    ],
    calculations: [
      'Max Hold Date = add_trading_sessions(entry_date, 4) using NSE exchange calendar (Entry Day = Session 1, Session 5 = +4 trading days).',
      'Unrealized & Realized Net P&L deducts exact effective-dated Indian equity delivery statutory charges (STT, Stamp, NSE Txn, IPFT, SEBI, Brokerage, DP, 18% GST).',
      'Hard Risk Guards: averaging down into a losing/invalidated holding and stop widening below original structural stop are both blocked at API & UI levels.',
    ],
    dataSourcesAndFreshness: [
      'Watchlist, holdings, event log, and deduplicated alerts persist in PostgreSQL 16 (Migration v12 tables).',
      'Live quote check runs only through authorized Upstox adapter when market is open; otherwise transparently discloses EOD_CLOSE_FALLBACK.',
    ],
    statusesAndBadges: [
      { badge: 'HOLD_SETUP_INTACT', tone: 'green', meaning: 'Breakout structure, stop distance, and session count remain healthy.' },
      { badge: 'STOP_MONITORING_IMPAIRED', tone: 'amber', meaning: 'EOD fallback price in use — always verify live broker quotes for active stops.' },
      { badge: 'STOP_BREACHED / TIME_EXIT_DUE', tone: 'red', meaning: 'Urgent exit review required (ZERO live broker orders ever sent automatically).' },
    ],
    filtersAndActions: [
      'Switch across Daily Action Plan, My Watchlist, My Portfolio, and Stop-Loss & Alerts.',
      'Promote watchlist names into holdings, record partial exits, scale intact winners, or trail stops upward.',
    ],
    buttonBehaviors: [
      { button: 'Evaluate Alerts Now', effect: 'Checks open holdings & active watchlist levels, persists deduplicated alerts, and returns alert counts.', writesOrNetwork: 'DB_AND_API' },
      { button: 'Partial / Exit / Trail Stop / Add Winner', effect: 'Updates PostgreSQL portfolio event ledger while enforcing anti-averaging-down and anti-stop-widening guards.', writesOrNetwork: 'PAPER_SIM' },
    ],
    passVsFail: {
      pass: ['Respect structural stops without widening, scale only intact winners, and exit remaining shares cleanly by NSE Trading Session 5.'],
      fail: ['Averaging down below entry price or holding past Session 5 without closing.'],
    },
    whatToDoNext: 'Use + Watchlist / + Portfolio from any Stock Research Terminal, review Daily Action Plan each morning, and keep stops tight.',
    limitationsAndTroubleshooting: [
      'Zero live broker execution exists anywhere; external holdings must be closed manually in your broker terminal.',
    ],
  },
  multibagger: {
    key: 'multibagger',
    tabNumber: 12,
    title: 'Multibagger Lab',
    subtitle: 'Isolated 5-year NSE wealth creation research, Common DNA, screeners & current candidates',
    purpose:
      'Dedicated long-term (5-year exact cohort) wealth-creation research lab inside NSE Swing Engine using isolated mb_* PostgreSQL tables and /api/multibagger/* endpoints with zero overlap with 1–5D swing scoring or risk limits.',
    metrics: [
      { name: 'Exact 5Y Cohort Multiple', meaning: 'Whole-share ₹1,00,000 net-of-cost Zerodha CNC ending wealth multiple across exact 5-year anniversary windows (Window A 2021–2026, Window B Trailing 5Y, Earlier OOS 2018–2023 & 2017–2022).' },
      { name: 'Common Multibagger DNA Lift', meaning: 'Company-deduplicated Winner vs Non-Winner separation with BH-FDR q-values, Cliff’s delta, and dual-era consistency.' },
      { name: 'MULTIBAGGER_RESEARCH_SCORE_V1', meaning: '15-dimension similarity & evidence score with Independent Skeptic rejection override — strictly EXPERIMENTAL_RESEARCH_RANKING, never a guaranteed 5x probability.' },
    ],
    calculations: [
      'All historical 5Y cohorts verify splits, bonuses, rights, cash dividends, and linked demerger successors against official NSE BhavCopies.',
      'Point-in-time XBRL financial and shareholding snapshots strictly filter broadcast_date <= as_of_date; missing fields remain NULL ("not found").',
    ],
    dataSourcesAndFreshness: [
      'Official NSE EQUITY_L, SME_EQUITY_L, symbolchange, delisted archives, and 23 BhavCopy PIT snapshots (2016–2026).',
      'Upstox V3 10-year daily prices (3.7M+ bars) and official NSE Ind-AS / Integrated Filing & SHP XBRL documents.',
    ],
    statusesAndBadges: [
      { badge: 'HIGH_PRIORITY_RESEARCH', tone: 'green', meaning: 'Passed completeness and Independent Skeptic checks with strong multi-dimension alignment.' },
      { badge: 'EXPERIMENTAL_RESEARCH_RANKING', tone: 'amber', meaning: 'Out-of-sample lift observed, labeled strictly as experimental research ranking.' },
      { badge: 'REJECTED / INSUFFICIENT_DATA', tone: 'red', meaning: 'Hard Skeptic red flag or incomplete PIT financial coverage — score capped honestly.' },
    ],
    filtersAndActions: [
      'Navigate across all 11 specialized sections: Overview, Historical Winners, Company Deep Dive, Compare, Common DNA, Archetypes, Current Screener, Winner Screeners, AI Workspace, Data Integrity, and Model & Validation.',
    ],
    buttonBehaviors: [
      { button: 'Daily / Quarterly / Event Refresh', effect: 'Runs dependency-aware append-only refresh on /api/multibagger/refresh without retraining frozen historical models.', writesOrNetwork: 'DB_AND_API' },
      { button: 'Run Editable Filter', effect: 'Evaluates customized PIT feature thresholds live across the current NSE Mainboard universe.', writesOrNetwork: 'READ_ONLY' },
    ],
    passVsFail: {
      pass: ['Verified PIT fundamentals, strong balance sheet / valuation alignment, and zero Skeptic rejection triggers.'],
      fail: ['Price-only momentum hype without verified PIT financials, or high leverage / pledge / governance red flags.'],
    },
    whatToDoNext: 'Start in Overview and Model & Validation to understand base rates and failure counts first, then explore Common DNA, Company Deep Dive, and Current Screener.',
    limitationsAndTroubleshooting: [
      'Past 5x winners do not guarantee future 5x returns; 2018–2023 train and 2021–2026 OOS test share calendar years 2021–2022 and are disclosed explicitly.',
    ],
  },
};

const TWELVE_METHOD_GUIDE = [
  { id: 'M01', name: 'Breakout Trading', role: 'ACTIVE_PRIMARY', cat: 'Price Action', desc: 'Buys confirmed daily closes clearing 20D/50D/52W/Range highs with 0.10% buffer and <=2.0% no-chase limit, followed by next-session 15m ORB+VWAP confirmation.' },
  { id: 'M02', name: 'Pullback Trading', role: 'DISABLED_BY_POLICY', cat: 'Price Action', desc: 'Explicitly disabled (0 points, 0 signals) to avoid catching falling dips during tight 1–5 trading session swings.' },
  { id: 'M03', name: 'Momentum Trading', role: 'ACTIVE_SUPPORTING', cat: 'Price Action', desc: 'Measures 1D–50D compounded returns, ROC(5/20), RSI(14), and MACD histogram acceleration/deceleration.' },
  { id: 'M04', name: 'Volume Expansion', role: 'ACTIVE_PRIMARY', cat: 'Volume & Flows', desc: 'Compares session volume strictly against prior 20D average (excluding today); requires >=1.50x plus >=₹5 Cr 20D median turnover.' },
  { id: 'M05', name: 'Delivery Buying', role: 'ACTIVE_PRIMARY', cat: 'Volume & Flows', desc: 'Compares official NSE delivery % against the stock’s own prior 20D median (missing = NOT_EVALUABLE, never 0, never infers buyer identity).' },
  { id: 'M06', name: 'Relative Strength', role: 'ACTIVE_PRIMARY', cat: 'Volume & Flows', desc: 'Compares 5D & 10D compounded excess performance vs Nifty 50 and primary sector/peer benchmark.' },
  { id: 'M07', name: 'Trend & Moving Averages', role: 'ACTIVE_PRIMARY', cat: 'Technical Analysis', desc: 'Uses 9/20/50 EMA, 200 SMA (when >=200d available), rising 20 EMA slope, and non-overlapping 5D HH/HL structure.' },
  { id: 'M08', name: 'Support & Resistance', role: 'CONTEXT_ONLY', cat: 'Technical Analysis', desc: 'Maps prior highs/lows & overhead resistance to enforce >=1.50R headroom; NEVER generates standalone entries or score bonuses.' },
  { id: 'M09', name: 'Volatility & ATR', role: 'DISABLED_BY_POLICY', cat: 'Technical Analysis', desc: 'ZERO ATR computed anywhere by policy lock. Structural risk is bounded strictly via breakout/ORL invalidation between 0.35% and 2.50%.' },
  { id: 'M10', name: 'News & Catalysts', role: 'ACTIVE_GATE_AND_SCORING', cat: 'Market Intelligence', desc: 'Checks point-in-time verified NSE filings & earnings blackouts; holds setups at PROVISIONAL while BSE_CORPORATE_FILINGS is NOT_CONFIGURED.' },
  { id: 'M11', name: 'F&O & Institutional Activity', role: 'ACTIVE_SUPPORTING', cat: 'Market Intelligence', desc: 'Evaluates stock-specific futures OI/basis & bulk deals fairly (no penalty for cash-only equities) and isolates market-wide FII/DII macro stats.' },
  { id: 'M12', name: 'Sector Rotation', role: 'ACTIVE_PRIMARY', cat: 'Market Intelligence', desc: 'Ranks all 10 Nifty indices and peer baskets so breakouts come from leading sectors with broad participation.' },
];

const WORKFLOW_STEPS = [
  {
    step: 1,
    tab: 'Data & Universe → Dashboard',
    title: 'Confirm Fresh Data & Understand the Market',
    detail: 'Verify 10/10 index snapshots, 0 blocking DQ errors, and EOD freshness. Read Nifty regime, breadth (>20 EMA), and top-ranked sectors.',
  },
  {
    step: 2,
    tab: 'Screener + Stock Ledger',
    title: 'Discover Every Potential Stock (Zero Omissions)',
    detail: 'Every one of the 501 unique constituents receives a persisted score, terminal state, and explanation. Sort by Score, 5D RS vs Nifty, or 5D Return.',
  },
  {
    step: 3,
    tab: 'Stock Ledger + Catalysts & News',
    title: 'Investigate Shortlisted & Rejected Stocks',
    detail: 'Open any stock’s Insight Report to inspect 1D–50D momentum, 9/20/50 EMA, 200 SMA, breakout levels, delivery %, F&O positioning, corporate catalysts, and every passed/failed rule.',
  },
  {
    step: 4,
    tab: 'Paper Trading & Trade Plans',
    title: 'Select Only Fully Cleared Next-Session Plans (Paper Only)',
    detail: 'Only stocks passing ALL technical, risk (>=1.5R net after statutory charges), and corporate clearance gates qualify. 0 cleared plans is valid; never trade provisional setups.',
  },
  {
    step: 5,
    tab: 'My Workspace → System & Audit / Backtest Lab',
    title: 'Manage 1–5 NSE Trading Sessions & Audit Results',
    detail: 'Session 1: 15m ORB + VWAP + STOD_RVOL entry confirmation. Sessions 2–4: monitor stop/T1/T2/failed breakout. Session 5: mandatory time exit if still open. Review multi-year edge honestly in System & Audit and Backtest Lab.',
  },
];

interface Props {
  tabKey: NseSwingTabKey;
  initialMode?: 'tab_guide' | 'workflow' | 'methods_reference';
  onClose: () => void;
  onSwitchTab?: (k: NseSwingTabKey) => void;
}

const badgeCls = (tone: 'green' | 'amber' | 'red' | 'sky' | 'slate') => {
  switch (tone) {
    case 'green':
      return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40';
    case 'amber':
      return 'bg-amber-500/15 text-amber-300 border-amber-500/40';
    case 'red':
      return 'bg-rose-500/15 text-rose-300 border-rose-500/40';
    case 'sky':
      return 'bg-sky-500/15 text-sky-300 border-sky-500/40';
    default:
      return 'bg-slate-700/40 text-slate-300 border-slate-600/60';
  }
};

export const NseSwingTabGuideModal: React.FC<Props> = ({ tabKey, initialMode = 'tab_guide', onClose, onSwitchTab }) => {
  const [activeKey, setActiveKey] = useState<NseSwingTabKey>(tabKey);
  const [mode, setMode] = useState<'tab_guide' | 'workflow' | 'methods_reference'>(initialMode);
  const guide = TAB_GUIDES[activeKey];

  return (
    <div
      className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-label={`Guide: ${guide.title}`}
    >
      <div className="bg-[#090e18] border border-sky-500/35 rounded-xl w-full max-w-5xl max-h-[90vh] flex flex-col shadow-2xl overflow-hidden">
        {/* Header */}
        <div className="px-5 py-3.5 bg-[#0d1526] border-b border-slate-800 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="p-2 rounded-lg bg-sky-500/15 border border-sky-500/30 text-sky-300">
              <BookOpen size={16} aria-hidden="true" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h2 className="text-sm font-bold text-white">{guide.title} — Guide &amp; Reference</h2>
              </div>
              <p className="text-[11px] text-slate-400 mt-0.5">{guide.subtitle}</p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setMode('tab_guide')}
              className={`px-2.5 py-1 rounded text-xs font-mono border ${mode === 'tab_guide' ? 'bg-sky-500/20 text-sky-200 border-sky-500/50' : 'bg-slate-800/60 text-slate-400 border-slate-700'}`}
            >
              <span>Tab Reference</span>
            </button>
            <button
              type="button"
              onClick={() => setMode('workflow')}
              className={`px-2.5 py-1 rounded text-xs font-mono border ${mode === 'workflow' ? 'bg-emerald-500/20 text-emerald-200 border-emerald-500/50' : 'bg-slate-800/60 text-slate-400 border-slate-700'}`}
            >
              <span>Daily 5-Step Walkthrough</span>
            </button>
            <button
              type="button"
              onClick={() => setMode('methods_reference')}
              className={`px-2.5 py-1 rounded text-xs font-mono border ${mode === 'methods_reference' ? 'bg-indigo-500/20 text-indigo-200 border-indigo-500/50' : 'bg-slate-800/60 text-slate-400 border-slate-700'}`}
            >
              <span>12 Methods, Patterns &amp; Timeframes Reference</span>
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close guide"
              className="p-1.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300"
            >
              <X size={16} aria-hidden="true" />
            </button>
          </div>
        </div>

        {/* Tab Quick-Switcher Strip */}
        <div className="px-5 py-2 bg-[#070b13] border-b border-slate-800/80 flex flex-wrap gap-1.5">
          {(Object.values(TAB_GUIDES) as TabGuideSpec[]).map((g) => (
            <button
              key={g.key}
              type="button"
              onClick={() => {
                setActiveKey(g.key);
                setMode('tab_guide');
              }}
              className={`px-2.5 py-1 rounded-full text-[11px] border transition-colors ${activeKey === g.key && mode === 'tab_guide'
                ? 'bg-sky-500/20 text-sky-200 border-sky-500/50 font-semibold'
                : 'bg-[#0b111e] text-slate-400 border-slate-800 hover:text-slate-200'
                }`}
            >
              <span>{g.title}</span>
            </button>
          ))}
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4 text-xs">
          {mode === 'methods_reference' ? (
            <div className="space-y-4">
              <div className="p-4 rounded-lg bg-indigo-500/10 border border-indigo-500/35 space-y-1.5">
                <h3 className="text-xs font-bold uppercase text-indigo-300">Complete 12-Method Framework (Long-Only 1–5 NSE Sessions)</h3>
                <p className="text-slate-200 leading-relaxed">
                  Every constituent of the 10-index universe is diagnosed across all 12 methods in 4 categories. <strong>M02 Pullback</strong> &amp; <strong>M09 ATR</strong> are strictly <strong>DISABLED_BY_POLICY</strong> (zero ATR, zero dips); <strong>M08 Support &amp; Resistance</strong> is strictly <strong>CONTEXT_ONLY</strong>.
                </p>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                {TWELVE_METHOD_GUIDE.map((m) => (
                  <div key={m.id} className="p-3 rounded-lg bg-[#0d1424] border border-slate-800 space-y-1">
                    <div className="flex items-center justify-between font-mono text-[11px]">
                      <strong className="text-white">{m.id} · {m.name} ({m.cat})</strong>
                      <span className={`px-1.5 py-0.5 rounded text-[9px] border ${m.role === 'DISABLED_BY_POLICY' ? 'bg-rose-500/20 text-rose-300 border-rose-500/40' : m.role === 'CONTEXT_ONLY' ? 'bg-indigo-500/20 text-indigo-300 border-indigo-500/40' : 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'}`}>
                        {m.role}
                      </span>
                    </div>
                    <p className="text-slate-300 leading-snug">{m.desc}</p>
                  </div>
                ))}
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div className="p-3.5 rounded-lg bg-[#0d1424] border border-slate-800 space-y-1.5">
                  <h4 className="font-bold uppercase text-sky-300">Multi-Timeframe Discipline (Weekly → Daily → 1H → 15m)</h4>
                  <ul className="list-disc pl-4 space-y-1 text-slate-300">
                    <li><strong>Weekly:</strong> Macro trend alignment &amp; structural context.</li>
                    <li><strong>Daily:</strong> Primary stock screening &amp; 5-session breakout detection.</li>
                    <li><strong>1-Hour:</strong> Setup structure aggregated from genuine 15m bars.</li>
                    <li><strong>15-Minute:</strong> Next-session 09:15–09:30 ORH + cumulative VWAP continuation. <em>A daily breakout does not automatically imply an intraday entry.</em></li>
                  </ul>
                </div>
                <div className="p-3.5 rounded-lg bg-[#0d1424] border border-slate-800 space-y-1.5">
                  <h4 className="font-bold uppercase text-amber-300">Breakout Patterns &amp; Workspace Rules</h4>
                  <ul className="list-disc pl-4 space-y-1 text-slate-300">
                    <li><strong>Patterns Detected:</strong> HISTORY_ATH, HIGH_52W, HIGH_50D, HIGH_20D, PREV_WEEK_HIGH, RANGE_5_20D, BULL_FLAG_STRUCTURAL, CUP_AND_HANDLE_STRUCTURAL, ORB_15M. Zero candlestick patterns.</li>
                    <li><strong>My Watchlist &amp; Portfolio:</strong> Zero averaging down, zero stop widening, 5 NSE trading session exit rule, and honest <code>STOP_MONITORING_IMPAIRED</code> disclosure whenever live quotes are absent.</li>
                  </ul>
                </div>
              </div>
            </div>
          ) : mode === 'workflow' ? (
            <div className="space-y-4">
              <div className="p-4 rounded-lg bg-sky-500/10 border border-sky-500/30 space-y-1.5">
                <div className="text-xs font-bold uppercase text-sky-300 flex items-center gap-1.5">
                  <Compass size={14} aria-hidden="true" />
                  <span>First-Time Walkthrough &amp; Daily 5-Session Swing Workflow (Paper Only)</span>
                </div>
                <p className="text-slate-200 leading-relaxed">
                  This engine evaluates all <strong>501 unique constituents</strong> across your 10 configured Nifty indices every trading session.
                  Holding period is strictly <strong>1–5 NSE trading sessions</strong> (Session 1 entry confirmation, Sessions 2–4 monitor, Session 5 mandatory time exit).
                  Zero live broker orders, zero ATR stops, zero pullbacks, and zero fabricated trade plans.
                </p>
              </div>
              <div className="space-y-2.5">
                {WORKFLOW_STEPS.map((ws) => (
                  <div key={ws.step} className="p-3.5 rounded-lg bg-[#0d1424] border border-slate-800 flex items-start gap-3">
                    <div className="w-7 h-7 rounded-full bg-sky-500/20 border border-sky-500/40 text-sky-300 font-mono font-bold flex items-center justify-center shrink-0">
                      {ws.step}
                    </div>
                    <div className="space-y-1">
                      <div className="text-[10px] font-mono text-sky-400 uppercase">{ws.tab}</div>
                      <div className="text-sm font-bold text-white">{ws.title}</div>
                      <p className="text-slate-300 leading-relaxed">{ws.detail}</p>
                    </div>
                  </div>
                ))}
              </div>
              <div className="p-3.5 rounded-lg bg-[#0d1424] border border-amber-500/30 space-y-1.5">
                <div className="text-xs font-bold uppercase text-amber-300">Maximum 5-Trading-Session Rule (NSE Trading Days, NOT Calendar Days)</div>
                <div className="grid grid-cols-2 md:grid-cols-5 gap-2 font-mono text-[11px] pt-1">
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800"><strong className="text-sky-300 block">Session 1</strong>15m ORB + VWAP entry confirmation</div>
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800"><strong className="text-slate-200 block">Session 2</strong>Monitor stop / T1 / T2 / invalidation</div>
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800"><strong className="text-slate-200 block">Session 3</strong>Monitor stop / T1 / T2 / invalidation</div>
                  <div className="p-2 rounded bg-[#070b12] border border-slate-800"><strong className="text-slate-200 block">Session 4</strong>Monitor stop / T1 / T2 / invalidation</div>
                  <div className="p-2 rounded bg-[#070b12] border border-rose-500/40"><strong className="text-rose-300 block">Session 5</strong>Mandatory time-based exit if open</div>
                </div>
              </div>
            </div>
          ) : (
            <>
              {/* 1. Purpose */}
              <div className="p-3.5 rounded-lg bg-[#0d1424] border border-sky-500/30">
                <h3 className="text-[11px] font-bold uppercase text-sky-400 mb-1">1. Purpose of This Tab</h3>
                <p className="text-slate-200 leading-relaxed">{guide.purpose}</p>
              </div>

              {/* 2. Key Metrics */}
              <div className="p-3.5 rounded-lg bg-[#0d1424] border border-slate-800 space-y-2">
                <h3 className="text-[11px] font-bold uppercase text-sky-400">2. What Each Metric Means</h3>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                  {guide.metrics.map((m) => (
                    <div key={m.name} className="p-2.5 rounded bg-[#070b12] border border-slate-800/90">
                      <div className="font-mono font-bold text-white text-[11px]">{m.name}</div>
                      <div className="text-slate-300 mt-0.5 leading-snug">{m.meaning}</div>
                    </div>
                  ))}
                </div>
              </div>

              {/* 3. Calculations & 4. Data Sources */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="p-3.5 rounded-lg bg-[#0d1424] border border-slate-800 space-y-1.5">
                  <h3 className="text-[11px] font-bold uppercase text-indigo-300">3. How Calculations Work</h3>
                  <ul className="list-disc pl-4 space-y-1 text-slate-300">
                    {guide.calculations.map((c, i) => <li key={i}>{c}</li>)}
                  </ul>
                </div>
                <div className="p-3.5 rounded-lg bg-[#0d1424] border border-slate-800 space-y-1.5">
                  <h3 className="text-[11px] font-bold uppercase text-emerald-300">4. Data Sources &amp; Freshness</h3>
                  <ul className="list-disc pl-4 space-y-1 text-slate-300">
                    {guide.dataSourcesAndFreshness.map((d, i) => <li key={i}>{d}</li>)}
                  </ul>
                </div>
              </div>

              {/* 5. Statuses & Badges */}
              <div className="p-3.5 rounded-lg bg-[#0d1424] border border-slate-800 space-y-2">
                <h3 className="text-[11px] font-bold uppercase text-sky-400">5. How to Interpret Statuses &amp; Badges</h3>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                  {guide.statusesAndBadges.map((s) => (
                    <div key={s.badge} className="p-2 rounded bg-[#070b12] border border-slate-800 flex items-start gap-2">
                      <span className={`font-mono text-[10px] px-1.5 py-0.5 rounded border shrink-0 ${badgeCls(s.tone)}`}>{s.badge}</span>
                      <span className="text-slate-300 leading-snug">{s.meaning}</span>
                    </div>
                  ))}
                </div>
              </div>

              {/* 6. Filters & Actions + 7. Button Behaviors */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="p-3.5 rounded-lg bg-[#0d1424] border border-slate-800 space-y-1.5">
                  <h3 className="text-[11px] font-bold uppercase text-slate-300">6. Available Filters &amp; Actions</h3>
                  <ul className="list-disc pl-4 space-y-1 text-slate-300">
                    {guide.filtersAndActions.map((f, i) => <li key={i}>{f}</li>)}
                  </ul>
                </div>
                <div className="p-3.5 rounded-lg bg-[#0d1424] border border-slate-800 space-y-2">
                  <h3 className="text-[11px] font-bold uppercase text-amber-300">7. What Happens When Each Button Is Clicked</h3>
                  <div className="space-y-1.5">
                    {guide.buttonBehaviors.map((b) => (
                      <div key={b.button} className="p-2 rounded bg-[#070b12] border border-slate-800">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono font-bold text-white text-[11px]">{b.button}</span>
                          <span className={`font-mono text-[9px] px-1.5 py-0.5 rounded border ${b.writesOrNetwork === 'READ_ONLY'
                            ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                            : b.writesOrNetwork === 'PAPER_SIM'
                              ? 'bg-sky-500/15 text-sky-300 border-sky-500/30'
                              : 'bg-amber-500/15 text-amber-300 border-amber-500/30'
                            }`}>
                            {b.writesOrNetwork === 'READ_ONLY' ? 'READ-ONLY' : b.writesOrNetwork === 'PAPER_SIM' ? 'PAPER SIM DB' : 'EXTERNAL API + DB'}
                          </span>
                        </div>
                        <div className="text-slate-300 mt-0.5">{b.effect}</div>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              {/* 8. Pass vs Fail */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="p-3.5 rounded-lg bg-emerald-500/5 border border-emerald-500/30 space-y-1.5">
                  <h3 className="text-[11px] font-bold uppercase text-emerald-300 flex items-center gap-1.5">
                    <CheckCircle2 size={13} aria-hidden="true" />
                    <span>8a. What Makes a Stock Pass</span>
                  </h3>
                  <ul className="list-disc pl-4 space-y-1 text-slate-200">
                    {guide.passVsFail.pass.map((p, i) => <li key={i}>{p}</li>)}
                  </ul>
                </div>
                <div className="p-3.5 rounded-lg bg-rose-500/5 border border-rose-500/30 space-y-1.5">
                  <h3 className="text-[11px] font-bold uppercase text-rose-300 flex items-center gap-1.5">
                    <ShieldAlert size={13} aria-hidden="true" />
                    <span>8b. What Makes a Stock Fail / Exclude</span>
                  </h3>
                  <ul className="list-disc pl-4 space-y-1 text-slate-200">
                    {guide.passVsFail.fail.map((f, i) => <li key={i}>{f}</li>)}
                  </ul>
                </div>
              </div>

              {/* 9. What to Do Next & 10. Known Limitations */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div className="p-3.5 rounded-lg bg-sky-500/10 border border-sky-500/35 space-y-1.5">
                  <h3 className="text-[11px] font-bold uppercase text-sky-300 flex items-center gap-1.5">
                    <ArrowRight size={13} aria-hidden="true" />
                    <span>9. What You Should Do Next</span>
                  </h3>
                  <p className="text-slate-100 leading-relaxed">{guide.whatToDoNext}</p>
                </div>
                <div className="p-3.5 rounded-lg bg-amber-500/5 border border-amber-500/30 space-y-1.5">
                  <h3 className="text-[11px] font-bold uppercase text-amber-300 flex items-center gap-1.5">
                    <AlertTriangle size={13} aria-hidden="true" />
                    <span>10. Known Limitations &amp; Troubleshooting</span>
                  </h3>
                  <ul className="list-disc pl-4 space-y-1 text-amber-100/90">
                    {guide.limitationsAndTroubleshooting.map((l, i) => <li key={i}>{l}</li>)}
                  </ul>
                </div>
              </div>
            </>
          )}
        </div>

        {/* Footer */}
        <div className="px-5 py-2.5 bg-[#0d1526] border-t border-slate-800 flex items-center justify-between text-[11px] font-mono text-slate-400">
          <span className="flex items-center gap-1.5">
            <Layers size={12} aria-hidden="true" className="text-sky-400" />
            <span>PAPER ONLY · 10-INDEX UNION (501 STOCKS) · MAX 5 TRADING SESSIONS · ZERO LIVE BROKER ORDERS</span>
          </span>
          <div className="flex items-center gap-2">
            {onSwitchTab && activeKey !== tabKey && (
              <button
                type="button"
                onClick={() => {
                  onSwitchTab(activeKey);
                  onClose();
                }}
                className="px-2.5 py-1 rounded bg-sky-600 hover:bg-sky-500 text-white font-bold"
              >
                <span>Open {guide.title}</span>
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              className="px-3 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200"
            >
              <span>Close Guide</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

export const TabGuideButton: React.FC<{ onClick: () => void; label?: string }> = ({ onClick, label = 'Guide' }) => (
  <button
    type="button"
    onClick={onClick}
    className="nse-ghost-btn"
  >
    <HelpCircle size={13} aria-hidden="true" focusable="false" />
    <span>{label}</span>
  </button>
);
