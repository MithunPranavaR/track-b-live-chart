import type { Candle, Interval, Level, Strategy } from '../types/market';

export interface StrategyDocumentation {
  shortSummary: string;
  targetPayoffNote: {
    isHardcoded: boolean;
    defaultRr: string;
    explanation: string;
  };
  steps: { title: string; detail: string }[];
  edgeCases: { rule: string; behavior: string }[];
}

export interface EvaluatedStrategySetup {
  id: string;
  strategyId: string;
  strategyName: string;
  strategyType: string;
  sessionDate: string;
  direction: 'LONG' | 'SHORT' | 'NEUTRAL';
  hasSignal: boolean;
  signalTime: number;
  entryTime: number;
  entryPrice: number;
  stopLoss: number;
  target: number;
  riskPoints: number;
  rewardPoints: number;
  rrRatio: number;
  orh?: number;
  orl?: number;
  orMid?: number;
  emaFast?: { time: number; value: number }[];
  emaSlow?: { time: number; value: number }[];
  reason: string;
  statusNote: string;
}

export function getStrategyDocumentation(strat: Strategy): StrategyDocumentation {
  const st = (strat.strategy_type || '').toLowerCase();
  const isInverse =
    st.includes('inverse') ||
    (strat.id || '').includes('inverse') ||
    (strat.name || '').toLowerCase().includes('inverse');
  const p = strat.parameters || {};
  const defaultRr = p.risk_reward_ratio ?? p.rr_ratio ?? 2.0;
  const orbMin = p.orb_window_minutes ?? 15;
  const startW = p.permitted_entry_start || '09:30';
  const endW = p.permitted_entry_end || '11:30';
  const sqOff = p.intraday_squareoff_time || '15:15';
  const maxTrades = p.max_trades_per_day ?? 1;

  function resolveBaseDoc(): StrategyDocumentation {
  if (st.includes('timing_wf1') || strat.id === 'strat_orb_v2_timing_wf1') {
    return {
      shortSummary:
        '[RESEARCH / PAPER PRESET] ORB DirectionalTiming WF v1 (S3 Leading Candidate) — Selected strictly on 2022–2025 discovery & validation without consulting 2026 holdout. Pairs prime 10:15/11:15 IST expansion windows and 25–120 pt OR regime bounds with causal completed-30m EMA9/EMA21 + slope directional agreement (NIFTY 2022–2026: 76T, PF 3.30, MaxDD 1.38%, +0.243R 2026 holdout).',
      targetPayoffNote: {
        isHardcoded: false,
        defaultRr: `${defaultRr}R : 1.0R`,
        explanation:
          `NOT hardcoded. Defaults to ${defaultRr}R and dynamically applies any risk_reward_ratio override from the Backtesting cockpit.`,
      },
      steps: [
        {
          title: '1. Causal Completed-30m EMA9 / EMA21 + Slope Agreement',
          detail: `Evaluates strictly completed 30m HTF candles (close_time <= ltf_close_ts, ${p.htf_ema_alignment || 'exchange_clock'} alignment). Requires EMA9 > EMA21, positive EMA21 slope, and confirmation close above both EMAs for LONG (symmetric for SHORT).`,
        },
        {
          title: '2. Prime 10:15 & 11:15 IST Institutional Expansion Focus',
          detail: `Blocks mid-morning chop (${(p.blocked_entry_windows || ['10:25-11:05', '11:25-11:35']).join(', ')} IST) and caps entries at ${endW} IST while preserving symmetrical LONG & SHORT participation.`,
        },
        {
          title: '3. Opening Range Regime Bounds & Opposite-OR Structural Stop',
          detail: `Requires OR width in [${p.min_or_width_points ?? 25}, ${p.max_or_width_points ?? 120}] pts, confirmation extension <= ${p.max_entry_extension_points ?? 40} pts, and places stop at opposite OR boundary ± ${p.structural_stop_buffer ?? 2.0} pts.`,
        },
      ],
      edgeCases: [
        {
          rule: 'Zero Look-Ahead Completed-HTF Bucket Discipline',
          behavior: 'Supports both 09:15-anchored exchange 30m buckets (default PF 3.30) and 09:30-anchored setup buckets (orb_anchored, PF 3.00), never reading uncompleted forming HTF candles.',
        },
        {
          rule: 'Research / Paper-Trading Scope Only',
          behavior: 'Registered as an immutable research preset; 2026 holdout sample is 8 trades (+0.243R). Automated live order execution is not enabled.',
        },
      ],
    };
  }

  if (st.includes('pruned_wf1') || strat.id === 'strat_orb_v2_3_pruned_wf1') {
    return {
      shortSummary:
        '[RESEARCH / PAPER PRESET] ORB Multi-Timeframe v2.3 Pruned WF v1 (S5 Parallel Challenger) — Selected via 2022–2025 leave-one-out ablation alongside untouched v2.3. Removes unhelpful 0.12×ATR volatility buffer and premature MFE profit protection while retaining OR Midpoint stop and prime breakout-quality rules (NIFTY 2022–2026: 79T, PF 2.47, +0.536R 2024–26 OOS, +0.384R 2026 holdout).',
      targetPayoffNote: {
        isHardcoded: false,
        defaultRr: `${defaultRr}R : 1.0R`,
        explanation:
          `NOT hardcoded. Defaults to ${defaultRr}R and dynamically applies any risk_reward_ratio override from the Backtesting cockpit.`,
      },
      steps: [
        {
          title: '1. Simplified Clean 3.0-pt Breakout Buffer & Next-Open Hold',
          detail: `Disables volatility_buffer_atr_mult (0.0) in favour of clean ${p.breakout_buffer_points ?? 3.0}-pt clearance, next-bar open outside OR validation, and <= ${p.max_entry_gap_atr_mult ?? 0.75}x ATR entry gap protection.`,
        },
        {
          title: '2. Candle Quality & Prime Window Filtering Retained',
          detail: `Enforces body/range >= ${p.min_body_to_range_ratio ?? 0.20}, extension <= ${p.max_entry_extension_points ?? 35} pts (2.0x ATR), OR width [20, 130] pts, and blocks 10:25–11:05 / 11:25–11:35 IST chop.`,
        },
        {
          title: '3. Unconstrained 1.5R Runners on OR Midpoint Stop',
          detail: 'Disables multi-stage MFE profit protection (enable_profit_protection = false) so consolidating breakouts are not stopped out prematurely before reaching 1.5R, while keeping OR Midpoint stop (hybrid ATR stop kept experimental).',
        },
      ],
      edgeCases: [
        {
          rule: 'Anti-Data-Snooping Stop Selection',
          behavior: 'Retains OR Midpoint because Hybrid ATR [0.8, 1.8] slightly trailed OR Midpoint on 2024–2025 validation (+0.509R vs +0.515R) despite higher 2026 holdout returns.',
        },
        {
          rule: 'Research / Paper-Trading Scope Only',
          behavior: '2026 holdout sample is 5 trades (+0.384R); preserved alongside untouched v2.3 for paper-trading comparison only.',
        },
      ],
    };
  }

  if (st.includes('failed_wf1') || strat.id === 'strat_orb_v2_failed_wf1') {
    return {
      shortSummary:
        '[RESEARCH / PAPER PRESET] ORB FailedBreakouts WF v1 (S1 Secondary Breakout-Quality Candidate) — Selected on 2022–2025 discovery & validation without consulting 2026 holdout. Combines 1-bar immediate LTF confirmation with stronger body/range >= 0.35 (FB-G) and dynamic B = max(3.0, 0.08×ATR) buffer (BUF-C) (NIFTY 2022–2026: 78T, PF 2.89, +0.343R 2026 holdout).',
      targetPayoffNote: {
        isHardcoded: false,
        defaultRr: `${defaultRr}R : 1.0R`,
        explanation:
          `NOT hardcoded. Defaults to ${defaultRr}R and dynamically applies any risk_reward_ratio override from the Backtesting cockpit.`,
      },
      steps: [
        {
          title: '1. Immediate 1-Bar Confirmation & Stronger Body Filter (>= 0.35)',
          detail: `Requires first-bar LTF confirmation (max_confirm_bars = 1) with min_body_to_range_ratio >= ${p.min_body_to_range_ratio ?? 0.35}, filtering marginal doji/wick pokes without starving trade count.`,
        },
        {
          title: '2. Modest ATR-Scaled Breakout Buffer B = max(3.0, 0.08 × ATR)',
          detail: `Applies ${p.min_breakout_buffer_points ?? 3.0}-pt floor on quiet NIFTY sessions while scaling clearance automatically on higher-ATR sessions and higher-priced indices.`,
        },
        {
          title: '3. Next-Bar Open Acceptance & 35-pt / 2.0x ATR Anti-Chase Cap',
          detail: 'Validates next-bar Open outside OR boundary and caps confirmation extension at 35 pts / 2.0x ATR.',
        },
      ],
      edgeCases: [
        {
          rule: 'Secondary Specialised Role',
          behavior: 'Acts as a breakout-quality entry selector rather than a post-entry trade manager; 2026 holdout sample is 4 trades (+0.343R).',
        },
      ],
    };
  }

  if (st.includes('failed_breakouts') || strat.id === 'strat_orb_v2_failed_breakouts') {
    return {
      shortSummary:
        'OrbVersion2Strategy_FailedBreakouts — Optimised for Audit Sections 2 & 3 ("The biggest problem: Failed breakouts"). Eliminates 1–3 bar immediate failed breakouts via 1-bar immediate LTF momentum follow-through (max_confirm_bars = 1), 35-pt anti-exhaustion extension cap, breakout candle body/range >= 0.30, 3-pt breakout buffer, and next-bar open validation outside OR.',
      targetPayoffNote: {
        isHardcoded: false,
        defaultRr: `${defaultRr}R : 1.0R`,
        explanation:
          `NOT hardcoded. Defaults to ${defaultRr}R and dynamically applies any risk_reward_ratio override from the Backtesting cockpit re-anchored to actual next-bar fill price.`,
      },
      steps: [
        {
          title: '1. Immediate 1-Bar LTF Momentum Follow-Through (max_confirm_bars = 1)',
          detail: 'Requires the very first LTF candle after the HTF breakout setup to confirm directionally and break the previous LTF High/Low — rejecting hesitant multi-bar stalls that produce immediate 1-to-2 bar FAILED_BREAKOUT losses.',
        },
        {
          title: '2. Breakout Candle Body Quality & 3-Point Clearance',
          detail: `Enforces min_body_to_range_ratio >= ${p.min_body_to_range_ratio ?? 0.30} and breakout_buffer_points = ${p.breakout_buffer_points ?? 3.0} pts so thin wicks and marginal 1-point pokes never arm entries.`,
        },
        {
          title: '3. Anti-Exhaustion Extension Cap (<= 35 pts)',
          detail: `Caps LTF confirmation distance beyond ORH/ORL at ${p.max_entry_extension_points ?? 35} pts and ${p.max_entry_extension_atr_mult ?? 2.0}x ATR to avoid buying the top of already-exhausted spikes.`,
        },
        {
          title: '4. Next-Bar Opening Price Acceptance Check',
          detail: 'Verifies at fill time that the next candle Open holds outside the Opening Range boundary; if the entry bar gaps back inside OR, execution is aborted (NEXT_BAR_OPEN_INSIDE_OR).',
        },
      ],
      edgeCases: [
        {
          rule: '1-Bar Expiry Discipline',
          behavior: 'If the first LTF bar after HTF setup close stalls inside the previous LTF extreme, the setup expires immediately rather than waiting 3 bars into mean-reversion.',
        },
        {
          rule: 'Next-Bar Open Inside OR Rejection',
          behavior: 'Eliminates instant 1-bar FAILED_BREAKOUT trades where the confirmation close barely cleared ORH/ORL but the fill candle immediately opened back inside the range.',
        },
      ],
    };
  }

  if (st.includes('chart_reveals') || st.includes('individual_charts') || strat.id === 'strat_orb_v2_chart_reveals') {
    return {
      shortSummary:
        'OrbVersion2Strategy_ChartReveals — Optimised for Audit Section 4 ("What the individual charts reveal"). Solves Pattern A (Breakout without acceptance, MFE <= 0.15R) via configurable Version A/B acceptance + OR Midpoint structural risk, and Pattern B (Initial profit +0.41R/+0.44R reversing to EOD loss) via multi-stage MFE profit protection.',
      targetPayoffNote: {
        isHardcoded: false,
        defaultRr: `${defaultRr}R : 1.0R`,
        explanation:
          `NOT hardcoded. Defaults to ${defaultRr}R and pairs dynamic R:R targets with multi-stage MFE profit protection.`,
      },
      steps: [
        {
          title: '1. Breakout Acceptance (Version A / Version B Configurable)',
          detail: `Supports Version A (strict LTF acceptance + next-bar open hold + 35-pt anti-chase cap) and Version B (2-consecutive LTF close acceptance outside OR + ${p.breakout_buffer_points ?? 3.0} pts).`,
        },
        {
          title: '2. OR Midpoint Structural Stop Efficiency',
          detail: 'Places structural stop at Opening Range Midpoint ± buffer, improving reward-to-risk geometry so intraday expansions reach 1.5R before midday exhaustion.',
        },
        {
          title: '3. Multi-Stage MFE Profit Protection (Pattern B Fix)',
          detail: `Once MFE >= ${p.profit_protect_activation_r ?? 0.40}R, tightens downside risk to ${p.profit_protect_stop_r ?? -0.45}R; at ${p.profit_protect_breakeven_r ?? 0.75}R locks Breakeven + ${p.profit_protect_be_offset_points ?? 2.0} pts; at ${p.swing_trail_activation_r ?? 0.90}R trails prior LTF candle extreme; at ${p.profit_lock_1r_trigger ?? 1.00}R locks +${p.profit_lock_1r_floor ?? 0.50}R.`,
        },
      ],
      edgeCases: [
        {
          rule: 'Causal Subsequent-Bar Stop Tightening',
          behavior: 'MFE thresholds achieved on bar k tighten the protective stop strictly starting from bar k + 1, guaranteeing zero intrabar look-ahead bias.',
        },
        {
          rule: 'Prevents Winning-to-EOD-Bleed Reversals',
          behavior: 'Directly protects setups like Trade #24 (+0.44R MFE) and Trade #49 (+0.41R MFE) from drifting into uncapped late-session losses.',
        },
      ],
    };
  }

  if (st.includes('directional_timing') || strat.id === 'strat_orb_v2_directional_timing') {
    return {
      shortSummary:
        'OrbVersion2Strategy_DirectionalTiming — Optimised for Audit Section 5 ("Directional & timing problem"). Retains both LONG and SHORT while blocking the losing 10:25–11:05 and 11:25–11:35 IST mid-morning chop windows to isolate the +₹2.16L 10:15 & 11:15 IST institutional expansion waves, paired with OR width regime bounds (25–120 pts).',
      targetPayoffNote: {
        isHardcoded: false,
        defaultRr: `${defaultRr}R : 1.0R`,
        explanation:
          `NOT hardcoded. Defaults to ${defaultRr}R and dynamically honors any risk_reward_ratio override from Backtesting.`,
      },
      steps: [
        {
          title: '1. Symmetrical LONG + SHORT Participation',
          detail: 'Preserves both Long and Short setups (both carry positive expectancy on NIFTY 50) without curve-fitting directional bias.',
        },
        {
          title: '2. Prime Institutional Expansion Window Filter',
          detail: `Blocks LTF confirmations inside mid-morning chop (${(p.blocked_entry_windows || ['10:25-11:05', '11:25-11:35']).join(', ')} IST) and caps cutoff at ${endW} IST, isolating the 10:15 and 11:15 IST post-HTF expansion waves.`,
        },
        {
          title: '3. Opening Range Width Regime Filter (25–120 pts)',
          detail: `Skips dead/compressed opening ranges (< ${p.min_or_width_points ?? 25} pts) and news-shock exhausted ranges (> ${p.max_or_width_points ?? 120} pts).`,
        },
      ],
      edgeCases: [
        {
          rule: 'Blocked Chop Window Diagnostic Logging',
          behavior: 'Setups maturing inside 10:25–11:05 or 11:25–11:35 IST are cleanly logged as ENTRY_TIME_BLOCKED_WINDOW in Skipped / Filtered telemetry.',
        },
        {
          rule: '2022 & 2026 Choppy Regime Defense',
          behavior: 'Eliminating 10:30–11:00 and 11:30 entries cuts drawdown in range-bound years by more than half while preserving trend-year upside.',
        },
      ],
    };
  }

  if (st.includes('code_fixes') || strat.id === 'strat_orb_v2_code_fixes') {
    return {
      shortSummary:
        'OrbVersion2Strategy_CodeFixes — Optimised for Audit Section 6 ("Code-level fixes A–D"). Implements volatility-adjusted buffer B = max(3.0, 0.12 × ATR_LTF), next-bar open boundary & 0.75x ATR gap validation, non-bypassable contiguous previous-candle extreme confirmation, and complete stream/OR/09:30-HTF-bucket verification.',
      targetPayoffNote: {
        isHardcoded: false,
        defaultRr: `${defaultRr}R : 1.0R`,
        explanation:
          `NOT hardcoded. Defaults to ${defaultRr}R and dynamically applies any risk_reward_ratio override re-anchored to actual fill price.`,
      },
      steps: [
        {
          title: '1. Fix A — Volatility-Adjusted Breakout Buffer',
          detail: `Replaces static 1-pt buffer (0.004% noise on NIFTY 24,000) with dynamic B = max(${p.min_breakout_buffer_points ?? 3.0}, ${p.volatility_buffer_atr_mult ?? 0.12} × ATR_LTF).`,
        },
        {
          title: '2. Fix B — Next-Bar Opening Price & Gap Guard',
          detail: `Validates next-bar Open holds outside ORH + B / ORL - B and rejects abnormal inter-bar gaps > ${p.max_entry_gap_atr_mult ?? 0.75}x ATR (EXCESSIVE_ENTRY_GAP).`,
        },
        {
          title: '3. Fix C & D — Contiguous Prev-LTF Extreme & Bucket Integrity',
          detail: 'Requires a strictly contiguous prior LTF bar (never bypassed on missing bars), verifies complete 09:15–09:30 OR bar count, validates 09:30-anchored HTF buckets, and records candle-close timestamps on close-based exits.',
        },
      ],
      edgeCases: [
        {
          rule: 'Missing Contiguous Prior LTF Candle',
          behavior: 'If a data gap prevents verifying the immediately preceding LTF candle High/Low, confirmation is skipped (MISSING_CONTIGUOUS_PREV_LTF_CANDLE) instead of silently bypassing.',
        },
        {
          rule: 'Close-Based Exit Timestamp Accuracy',
          behavior: 'FAILED_BREAKOUT, NO_FOLLOW_THROUGH, and TIME_STOP exits record candle completion timestamp (open + tf_seconds) rather than candle open timestamp.',
        },
      ],
    };
  }

  if (st.includes('orb_version2_3') || st.includes('orb_version2.3') || strat.id === 'strat_orb_version2_3') {
    return {
      shortSummary:
        'ORB Multi-Timeframe v2.3 (OrbVersion2Strategy_v2_3) — Complete Research Synthesis (Sections 8, 9 & 10). Unifies Priority 0 breakout acceptance (next-bar open hold, 0.75x ATR gap guard, volatility buffer B = max(3.0, 0.12×ATR)), Priority 1 candle quality & prime 10:15/11:15 expansion windows, Priority 2 multi-stage MFE profit protection + OR Midpoint stop, and 13-point Trade-Quality Analytics.',
      targetPayoffNote: {
        isHardcoded: false,
        defaultRr: `${defaultRr}R : 1.0R`,
        explanation:
          `NOT hardcoded. Defaults to ${defaultRr}R and dynamically accepts any risk_reward_ratio override from Backtesting.`,
      },
      steps: [
        {
          title: '1. Priority 0 — Genuine Breakout Acceptance & Volatility Buffer',
          detail: `Enforces B = max(${p.min_breakout_buffer_points ?? 3.0}, ${p.volatility_buffer_atr_mult ?? 0.12} × ATR_LTF), next-bar Open outside OR + buffer, and max entry gap <= ${p.max_entry_gap_atr_mult ?? 0.75}x ATR (supports Version A, Version B 2-bar acceptance, and bounded Retest-and-Reclaim).`,
        },
        {
          title: '2. Priority 1 — Candle Quality, Prime Windows & OR Regime',
          detail: `Requires 1-bar immediate LTF confirmation, body/range >= ${p.min_body_to_range_ratio ?? 0.30}, extension <= ${p.max_entry_extension_points ?? 35} pts, OR width within [25, 120] pts, and filters out 10:25–11:05 / 11:25–11:35 IST mid-morning chop.`,
        },
        {
          title: '3. Priority 2 — OR Midpoint Stop + Multi-Stage Profit Protection',
          detail: `Combines OR Midpoint structural risk with causal MFE profit protection (${p.profit_protect_activation_r ?? 0.45}R risk tightening, ${p.profit_protect_breakeven_r ?? 0.80}R breakeven lock, ${p.swing_trail_activation_r ?? 0.95}R swing trail, ${p.profit_lock_1r_trigger ?? 1.05}R +0.50R floor).`,
        },
        {
          title: '4. Section 10 — 13-Point Trade-Quality Analytics & Failure Classifier',
          detail: 'Attaches full HTF/LTF OHLC, OR width, ATR, EMA trend context, gap/extension telemetry, and automated failure classification (IMMEDIATE_BREAKOUT_REJECTION, ACCEPTED_REVERSED_AFTER_PARTIAL_MFE, etc.) to every trade and CSV export.',
        },
      ],
      edgeCases: [
        {
          rule: 'Separate-Candle Retest-and-Reclaim Mode',
          behavior: 'When entry_mode = "retest_and_reclaim", requires bar k1 to pull back into the bounded retest zone near ORH/ORL without closing across OR midpoint, and a strictly subsequent bar k2 > k1 to reclaim above/below the retest bar extreme.',
        },
        {
          rule: 'Automated Post-Trade Failure Taxonomy',
          behavior: 'Every non-winning trade is automatically classified into IMMEDIATE_BREAKOUT_REJECTION, ACCEPTED_NO_FOLLOW_THROUGH, ACCEPTED_REVERSED_AFTER_PARTIAL_MFE, CHOP_TIME_DECAY, or OVEREXTENDED_ENTRY_REVERSAL.',
        },
      ],
    };
  }

  if (st.includes('orb_version2_2') || st.includes('orb_version2.2') || strat.id === 'strat_orb_version2_2') {
    const maxConfirmBars = p.max_confirm_bars ?? 3;
    return {
      shortSummary:
        'Hardened Multi-Timeframe Opening Range Breakout (OrbVersion2.2Strategy) with a chronological HTF/LTF state machine, strict previous-LTF-candle High/Low breakout confirmation, automatic setup expiry after max_confirm_bars, and dual ATR + point extension protection.',
      targetPayoffNote: {
        isHardcoded: false,
        defaultRr: `${defaultRr}R : 1.0R`,
        explanation:
          `NOT hardcoded. Stored default is ${defaultRr}R, and dynamically applies any risk_reward_ratio override from the Backtesting cockpit re-anchored to actual next-bar Open ± slippage.`,
      },
      steps: [
        {
          title: '1. Opening Range Freeze (09:15–09:30 IST) & Stream Verification',
          detail: `Verifies that supplied setup_candles and entry_candles match configured timeframes, and freezes ORH/ORL strictly from [09:15, 09:30) IST.`,
        },
        {
          title: '2. Chronological HTF Setup & Real-Time Invalidation',
          detail: `Advances the HTF pointer chronologically as each LTF bar opens (htf.close_time <= ltf.open_time). Arms Long when directional HTF Close > ORH + ${p.breakout_buffer_points ?? 1.0} pt (Short when < ORL - ${p.breakout_buffer_points ?? 1.0} pt), and immediately cancels pending setups if a subsequent HTF bar closes back inside [ORL, ORH].`,
        },
        {
          title: '3. Stricter LTF Confirmation (Breaks Previous LTF High / Low)',
          detail: `Requires the LTF confirmation candle to close outside ORH/ORL + buffer, in the breakout polarity (Close > Open for Long; Close < Open for Short), AND clear the previous LTF candle's High (Long: ltf.close > prev_ltf.high) or Low (Short: ltf.close < prev_ltf.low) within ${maxConfirmBars} LTF bars.`,
        },
        {
          title: '4. Extension Guard & Entry-Candle Excursion Evaluation',
          detail: `Enforces max_entry_extension_points (${p.max_entry_extension_points ?? 50} pts) and ${p.max_entry_extension_atr_mult ?? 2.5}x ATR, fills at next LTF bar Open ± slippage, and evaluates MFE/MAE, Stop Loss, and Target starting on the entry candle itself.`,
        },
      ],
      edgeCases: [
        {
          rule: 'Chronological Intervening HTF Invalidation',
          behavior: 'If a 09:45 HTF setup does not confirm before 10:00 and the 09:45–10:00 HTF bar closes back inside the Opening Range, the setup is immediately invalidated at 10:00 (SETUP_INVALIDATED_RETURNED_TO_RANGE) so no 10:05+ LTF bar can trigger on it.',
        },
        {
          rule: `Stale Setup Expiry (${maxConfirmBars} LTF Bars)`,
          behavior: `If an HTF setup fails to confirm within ${maxConfirmBars} LTF candles (${maxConfirmBars * 5}m on a 5m chart), it expires automatically (SETUP_EXPIRED_STALE / LTF_CONFIRMATION_FAILED_PREV_EXTREME).`,
        },
        {
          rule: 'LTF Deep Return-to-Range Invalidation',
          behavior: `If an LTF candle closes across the Opening Range midpoint (${p.ltf_invalidation_mode || 'or_midpoint'}) before confirming, the pending setup is immediately cancelled (LTF_INVALIDATED_DEEP_RETURN_TO_RANGE).`,
        },
      ],
    };
  }

  if (st.includes('orb_version2') || strat.id === 'strat_orb_version2') {
    return {
      shortSummary:
        'Multi-Timeframe (MTF) Opening Range Breakout that freezes the 15-minute Opening Range (09:15–09:30 IST), waits for a Higher-Timeframe (HTF: e.g., 1h or 30m) candle to close decisively outside the range + buffer, and then enters only after a Lower-Timeframe (LTF: e.g., 30m, 15m, or 5m) candle confirms in the breakout direction.',
      targetPayoffNote: {
        isHardcoded: false,
        defaultRr: `${defaultRr}R : 1.0R`,
        explanation:
          `NOT hardcoded. While stored in PostgreSQL with a default of ${defaultRr}R, the engine dynamically reads risk_reward_ratio (overridable in the Backtesting cockpit via Target Payoff Ratio from 1.0R to 3.0R+ and re-anchored to actual fill price ± slippage).`,
      },
      steps: [
        {
          title: '1. Opening Range Freeze (09:15–09:30 IST)',
          detail: `Computes ORH (High) and ORL (Low) strictly from completed candles in [09:15, 09:30) IST using 15m range_candles so higher timeframes (30m/1h) never leak post-09:30 prices into the Opening Range.`,
        },
        {
          title: '2. Higher-Timeframe (HTF) Setup Completion',
          detail: `Evaluates completed HTF candles (whose close_time > 09:30 IST and <= ${endW} IST). A Long setup arms when HTF Close > ORH + ${p.breakout_buffer_points ?? 1.0} pt; a Short setup arms when HTF Close < ORL - ${p.breakout_buffer_points ?? 1.0} pt.`,
        },
        {
          title: '3. Lower-Timeframe (LTF) Entry Confirmation',
          detail: `Scans LTF candles strictly at or after the HTF setup close timestamp (${String(p.entry_mode) === 'retest_confirmation' || p.entry_mode === 'breakout_retest' ? 'waits for a pullback within retest tolerance of ORH/ORL followed by a directional continuation close' : 'requires a bullish LTF close > open above ORH+buffer for Long, or bearish LTF close < open below ORL-buffer for Short'}).`,
        },
        {
          title: '4. Next-Bar Fill, Structural Stop & Dynamic R:R Target',
          detail: `Fills at the next LTF bar Open ± slippage. Places structural stop at opposite OR boundary ± ${p.structural_stop_buffer ?? 2.0} pts (re-anchored to actual fill price) and sets Target = Entry ± (R:R × Risk Distance).`,
        },
        {
          title: `5. Intraday Exit & ${sqOff} IST Mandatory Square-Off`,
          detail: `Monitors Hard Stop, Target, Early Failed-Breakout, and Rule E No-Follow-Through on every bar until mandatory intraday flat square-off at ${sqOff} IST (${maxTrades} trade/day max).`,
        },
      ],
      edgeCases: [
        {
          rule: 'HTF Return-to-Range Invalidation',
          behavior: 'If a pending HTF setup does not trigger on LTF and the next HTF candle closes back inside [ORL, ORH], the setup is immediately cancelled (SETUP_INVALIDATED_RETURNED_TO_RANGE).',
        },
        {
          rule: 'Overextended Breakout Guard',
          behavior: `If the LTF confirmation candle closes more than ${p.max_entry_extension_points ?? 50} pts beyond ORH/ORL, the trade is skipped (OVEREXTENDED_BREAKOUT) to avoid chasing exhausted spikes.`,
        },
        {
          rule: 'Same-Bar Stop & Target Collision',
          behavior: 'Under conservative_stop_first policy, if a single candle touches both Stop Loss and Target, the engine pessimistically records a STOP_LOSS first.',
        },
        {
          rule: '1-Lot Minimum Risk Budget Enforcement',
          behavior: 'If 1 lot (25/75/65 units × [stop_pts + 2×slippage] + brokerage) exceeds the 1% capital risk budget, the trade is skipped (RISK_BUDGET_BELOW_MINIMUM_LOT).',
        },
        {
          rule: 'Rule E (No-Follow-Through) & Failed Breakout',
          behavior: 'Exits early if MFE < 0.25R after 6 bars (NO_FOLLOW_THROUGH) or if a completed bar closes back inside the Opening Range (FAILED_BREAKOUT).',
        },
      ],
    };
  }

  if (st.includes('india_orb_pdh_pdl') || strat.id === 'strat_india_orb_pdh_pdl') {
    return {
      shortSummary:
        'Single-timeframe 15-minute Opening Range Breakout combined with a Previous Day High / Low (PDH/PDL) overhead resistance/support clearance filter and an Opening Range Midpoint stop-loss.',
      targetPayoffNote: {
        isHardcoded: false,
        defaultRr: `${defaultRr}R : 1.0R`,
        explanation:
          `NOT hardcoded. Defaults to ${defaultRr}R in Strategy Lab, but dynamically accepts any risk_reward_ratio override from the Backtesting cockpit.`,
      },
      steps: [
        {
          title: `1. ${orbMin}m Opening Range & Prior-Day PDH/PDL Calculation`,
          detail: `Computes ORH, ORL, and Midpoint M = (ORH + ORL)/2 from [09:15, 09:30) IST, and causal PDH/PDL strictly from the prior trading session (d - 1).`,
        },
        {
          title: '2. Breakout + PDH/PDL Clearance Filter',
          detail: `Within ${startW}–${endW} IST, requires candle close > ORH and (if PDH filter enabled) close >= PDH × (1 - ${p.pdh_pdl_buffer_pct ?? 0.05}%) so Long breakouts do not fire directly into overhead PDH resistance (symmetric for Short vs PDL).`,
        },
        {
          title: '3. OR Midpoint Stop-Loss & Next-Bar Execution',
          detail: `Places Stop Loss at the Opening Range Midpoint (${p.stop_loss_type || 'or_midpoint'}) — cutting stop distance in half relative to opposite-boundary ORB — and fills on the next bar Open ± slippage.`,
        },
        {
          title: `4. Intraday Management (${maxTrades} Trades/Day Max)`,
          detail: `Allows up to ${maxTrades} trades per session within the entry window and squares off all open positions at ${sqOff} IST.`,
        },
      ],
      edgeCases: [
        {
          rule: 'Tight Midpoint Stop vs Capital Tier Interaction',
          behavior: 'Because OR Midpoint stop distance is half of the full OR width, 1-lot risk is smaller (admitting more setups on ₹1,00,000 capital), but tighter stops experience higher intrabar whip-saw frequency on 5m/15m.',
        },
        {
          rule: 'First Session / Missing Prior Day Guard',
          behavior: 'If no prior session exists in the series, PDH/PDL filter gracefully degrades to pure ORB without crashing.',
        },
        {
          rule: 'Multi-Trade Daily Loss Cutoff',
          behavior: `If cumulative realized loss on the session reaches -₹${(p.max_daily_loss ?? 15000).toLocaleString('en-IN')}, any second trade signal that day is blocked (MAX_DAILY_LOSS_REACHED).`,
        },
      ],
    };
  }

  if (st.includes('ema') || strat.id.includes('ema')) {
    const isInverseEma =
      st.includes('inverse') ||
      strat.id.includes('inverse') ||
      strat.name.toLowerCase().includes('inverse');
    return {
      shortSummary: isInverseEma
        ? 'Exact directional inverse of NIFTY 20/50 EMA Trend Pullback (InverseEmaPullbackStrategy). Evaluates identical 20/50 EMA pullback conditions, timing window, and daily trade caps, but reverses every LONG signal into a SHORT and every SHORT signal into a LONG with recalculated stop-loss and target.'
        : 'Intraday trend-pullback strategy that identifies established directional trends using the 20 EMA and 50 EMA and enters when price pulls back to test the fast 20 EMA and rejects it with a continuation candle.',
      targetPayoffNote: {
        isHardcoded: false,
        defaultRr: `${defaultRr}R : 1.0R`,
        explanation:
          `NOT hardcoded. Uses risk_reward_ratio (default ${defaultRr}R) multiplied by stop_loss_points (${p.stop_loss_points ?? 25} pts), and updates dynamically when overridden in Backtesting.`,
      },
      steps: [
        {
          title: `1. Trend Filter (${p.fast_ema ?? 20} EMA vs ${p.slow_ema ?? 50} EMA)`,
          detail: `Requires 60+ warmup bars. Uptrend when Fast EMA (${p.fast_ema ?? 20}) > Slow EMA (${p.slow_ema ?? 50}); Downtrend when Fast EMA < Slow EMA.`,
        },
        {
          title: isInverseEma ? '2. Pullback Trigger & Directional Inversion' : '2. Pullback Touch & Continuation Trigger',
          detail: isInverseEma
            ? `Uses the exact same 20 EMA touch + candle close condition (${startW}–${endW} IST), then flips the trade direction (Original LONG → Inverse SHORT; Original SHORT → Inverse LONG).`
            : `In an Uptrend (${startW}–${endW} IST), triggers Long when the previous bar Low touched/undercut the 20 EMA and the current bar closes green (Close > Open) back above the 20 EMA.`,
        },
        {
          title: '3. Fixed-Point Stop & R:R Target',
          detail: `Applies a ${p.stop_loss_points ?? 25} pt stop loss from fill price and sets Target = Entry ± (${defaultRr} × ${p.stop_loss_points ?? 25} pts) for the ${isInverseEma ? 'inverted' : 'triggered'} direction.`,
        },
      ],
      edgeCases: [
        {
          rule: 'Warmup Guard (< 60 Bars)',
          behavior: 'Returns zero signals if fewer than 60 candles are provided, preventing unstable initial EMA values.',
        },
        {
          rule: 'Choppy Sideways Whip-Saw Protection',
          behavior: `Caps frequency at ${maxTrades} trades/day and halts trading for the session if daily loss exceeds ₹${(p.max_daily_loss ?? 12000).toLocaleString('en-IN')}.`,
        },
      ],
    };
  }

  const isUnconstrained = strat.name.toLowerCase().includes('baseline') || (p.max_stop_distance_points ?? 75) === 0;
  return {
    shortSummary: isUnconstrained
      ? 'Unconstrained baseline 15-minute Opening Range Breakout (v0.1) that takes the first candle-close breakout beyond ORH/ORL + buffer without maximum stop-distance caps or PDH/PDL room filters — serving as the clean scientific control benchmark.'
      : 'Quantitative Field-Guide Opening Range Breakout (ORB-version1) with structural/ATR stop-loss bounds, overextension guard, opposing PDH/PDL room check (requires >= 60% target clearance), and strict 1-trade-per-day discipline.',
    targetPayoffNote: {
      isHardcoded: false,
      defaultRr: `${defaultRr}R : 1.0R`,
      explanation:
        `NOT hardcoded. Stored default is ${defaultRr}R, but both generate_signals() and run_backtest_simulation() dynamically apply the user-selected Target Payoff Ratio (R:R).`,
    },
    steps: [
      {
        title: `1. Mathematical Opening Range [09:15, ${ orbMin === 15 ? '09:30' : '09:15+Δ' }) IST`,
        detail: `Freezes ORH = max(High) and ORL = min(Low) across the first ${orbMin} minutes. When evaluated on 30m/1h charts, uses 15m range_candles to prevent look-ahead bias.`,
      },
      {
        title: `2. Breakout Trigger & Confirmation (${startW}–${endW} IST)`,
        detail: `Triggers Long when candle Close > ORH + ${p.breakout_buffer_points ?? 1.0} pt (or Short when Close < ORL - ${p.breakout_buffer_points ?? 1.0} pt). Supports breakout_confirmation or 3-bar breakout_retest mode.`,
      },
      {
        title: '3. Stop-Loss & Quality Filters',
        detail: isUnconstrained
          ? `Places structural stop at opposite OR boundary ± ${p.structural_stop_buffer ?? 2.0} pts without artificial max-stop rejection.`
          : `Places stop at ${p.stop_loss_type || 'or_opposite'} ± ${p.structural_stop_buffer ?? 2.0} pts; enforces min stop (${p.min_stop_distance_points ?? 10} pts), max stop (${p.max_stop_distance_points ?? 75} pts), max extension (${p.max_entry_extension_points ?? 50} pts), and >=60% room to opposing PDH/PDL.`,
      },
      {
        title: `4. Execution & ${sqOff} IST Flat Rule`,
        detail: `Enters at next candle Open ± slippage, enforces ${maxTrades} trade/day maximum, and squares off at ${sqOff} IST.`,
      },
    ],
    edgeCases: [
      {
        rule: 'Outside-Range Bar Collision Guard',
        behavior: 'If a single giant candle breaches both ORH + buffer and ORL - buffer simultaneously, the bar is skipped to avoid directional ambiguity.',
      },
      {
        rule: 'Opposing PDH/PDL Room Filter (ORB-v1)',
        behavior: isUnconstrained
          ? 'Disabled in Baseline v0.1 so all raw breakouts are benchmarked.'
          : 'If a Long breakout occurs below PDH and (PDH - Close) < 60% of planned target distance, the setup is skipped (INSUFFICIENT_ROOM_TO_PDH).',
      },
      {
        rule: 'Strict 1-Lot Risk Budget Enforcement',
        behavior: 'Skips trade (RISK_BUDGET_BELOW_MINIMUM_LOT) if 1 lot stop-out loss + slippage + brokerage exceeds the 1% account risk budget.',
      },
    ],
  };
  }

  const baseDoc = resolveBaseDoc();
  if (!isInverse || st.includes('ema')) {
    return baseDoc;
  }
  return {
    ...baseDoc,
    shortSummary: `[INVERSE STRATEGY — OPPOSITE SIGNALS (LONG ↔ SHORT)] ${baseDoc.shortSummary}`,
    steps: [
      {
        title: '0. Directional Signal Inversion (100% Mirrored Trade Direction)',
        detail:
          'When the base strategy triggers LONG (or BUY CE), this Inverse strategy executes SHORT (BUY PE). When the base triggers SHORT (or BUY PE), this Inverse executes LONG (BUY CE). Stop loss and target distances are preserved symmetrically around entry price.',
      },
      ...baseDoc.steps,
    ],
  };
}

function getIstParts(unixSeconds: number): { dateStr: string; minutes: number; timeStr: string } {
  const dt = new Date(unixSeconds * 1000);
  const dateStr = dt.toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' });
  const timeStr = new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(dt);
  const [hh, mm] = timeStr.split(':').map((x) => parseInt(x, 10) || 0);
  return { dateStr, minutes: hh * 60 + mm, timeStr };
}

function calcEma(values: number[], period: number): number[] {
  const out = new Array(values.length).fill(0);
  if (values.length === 0) return out;
  const k = 2 / (period + 1);
  let ema = values[0];
  out[0] = ema;
  for (let i = 1; i < values.length; i++) {
    ema = values[i] * k + ema * (1 - k);
    out[i] = Number(ema.toFixed(2));
  }
  return out;
}

export function evaluateStrategyIndicatorOnChart(
  strat: Strategy,
  candles: Candle[],
  levels: Level[],
  _interval: Interval,
  overrideRr?: number,
): EvaluatedStrategySetup | null {
  if (!candles || candles.length === 0) return null;

  // Group candles by IST session date and inspect the latest displayed session
  const byDate = new Map<string, Candle[]>();
  for (const c of candles) {
    const { dateStr } = getIstParts(c.time);
    const arr = byDate.get(dateStr) ?? [];
    arr.push(c);
    byDate.set(dateStr, arr);
  }
  const dates = Array.from(byDate.keys()).sort();
  const latestDate = dates[dates.length - 1];
  const sessionCandles = byDate.get(latestDate) ?? candles;
  if (sessionCandles.length === 0) return null;

  const p = strat.parameters || {};
  const rr = overrideRr ?? p.risk_reward_ratio ?? p.rr_ratio ?? 2.0;
  const st = (strat.strategy_type || '').toLowerCase();

  // Case 1: EMA Pullback Strategy (Standard & Inverse)
  if (st.includes('ema') || strat.id.includes('ema')) {
    const isInverseEma =
      st.includes('inverse') ||
      strat.id.includes('inverse') ||
      strat.name.toLowerCase().includes('inverse');
    const fastP = Number(p.fast_ema ?? 20);
    const slowP = Number(p.slow_ema ?? 50);
    const slPts = Number(p.stop_loss_points ?? 25);
    const closes = candles.map((c) => c.close);
    const fastArr = calcEma(closes, fastP);
    const slowArr = calcEma(closes, slowP);

    const emaFast = candles.map((c, idx) => ({ time: c.time, value: fastArr[idx] }));
    const emaSlow = candles.map((c, idx) => ({ time: c.time, value: slowArr[idx] }));

    // Scan latest session for pullback signal
    let foundIdx = -1;
    let dir: 'LONG' | 'SHORT' = 'LONG';
    for (let i = Math.max(1, candles.length - sessionCandles.length); i < candles.length; i++) {
      const c = candles[i];
      const prev = candles[i - 1];
      const { minutes } = getIstParts(c.time);
      if (minutes < 9 * 60 + 45 || minutes > 14 * 60) continue;
      const f = fastArr[i];
      const s = slowArr[i];
      if (f > s && prev.low <= f && c.close > f && c.close > c.open) {
        foundIdx = i;
        dir = isInverseEma ? 'SHORT' : 'LONG';
        break;
      }
      if (f < s && prev.high >= f && c.close < f && c.close < c.open) {
        foundIdx = i;
        dir = isInverseEma ? 'LONG' : 'SHORT';
        break;
      }
    }

    if (foundIdx !== -1) {
      const sigBar = candles[foundIdx];
      const entryBar = candles[Math.min(candles.length - 1, foundIdx + 1)];
      const entryPrice = Number(sigBar.close.toFixed(2));
      const stopLoss = Number((dir === 'LONG' ? entryPrice - slPts : entryPrice + slPts).toFixed(2));
      const rewardPts = Number((slPts * rr).toFixed(2));
      const target = Number((dir === 'LONG' ? entryPrice + rewardPts : entryPrice - rewardPts).toFixed(2));
      return {
        id: `setup_${strat.id}_${latestDate}`,
        strategyId: strat.id,
        strategyName: strat.name,
        strategyType: strat.strategy_type,
        sessionDate: latestDate,
        direction: dir,
        hasSignal: true,
        signalTime: sigBar.time,
        entryTime: entryBar.time,
        entryPrice,
        stopLoss,
        target,
        riskPoints: slPts,
        rewardPoints: rewardPts,
        rrRatio: rr,
        emaFast,
        emaSlow,
        reason: `${dir} 20/50 EMA ${isInverseEma ? 'Inverse ' : ''}Pullback @ ₹${entryPrice.toLocaleString('en-IN')}`,
        statusNote: 'Signal triggered on session — review Ghost setup to Confirm or Skip',
      };
    }

    // No signal yet: project prospective setup from current 20 EMA trend
    const lastIdx = candles.length - 1;
    const lastC = candles[lastIdx];
    const fLast = fastArr[lastIdx];
    const sLast = slowArr[lastIdx];
    const baseDir: 'LONG' | 'SHORT' = fLast >= sLast ? 'LONG' : 'SHORT';
    const projDir: 'LONG' | 'SHORT' = isInverseEma ? (baseDir === 'LONG' ? 'SHORT' : 'LONG') : baseDir;
    const entryPrice = Number(fLast.toFixed(2));
    const stopLoss = Number((projDir === 'LONG' ? entryPrice - slPts : entryPrice + slPts).toFixed(2));
    const rewardPts = Number((slPts * rr).toFixed(2));
    const target = Number((projDir === 'LONG' ? entryPrice + rewardPts : entryPrice - rewardPts).toFixed(2));

    return {
      id: `setup_${strat.id}_${latestDate}`,
      strategyId: strat.id,
      strategyName: strat.name,
      strategyType: strat.strategy_type,
      sessionDate: latestDate,
      direction: projDir,
      hasSignal: false,
      signalTime: lastC.time,
      entryTime: lastC.time,
      entryPrice,
      stopLoss,
      target,
      riskPoints: slPts,
      rewardPoints: rewardPts,
      rrRatio: rr,
      emaFast,
      emaSlow,
      reason: `Pending ${projDir} 20 EMA Pullback Zone @ ₹${entryPrice.toLocaleString('en-IN')}`,
      statusNote: 'Awaiting pullback touch & continuation candle close',
    };
  }

  // Case 2: All Opening Range Breakout (ORB) family strategies
  const orbMinutes = Number(p.orb_window_minutes ?? 15);
  const freezeMin = 9 * 60 + 15 + orbMinutes;
  const bufferPts = Number(p.breakout_buffer_points ?? 1.0);
  const structBuf = Number(p.structural_stop_buffer ?? 2.0);
  const slType = String(p.stop_loss_type || p.stop_loss_mode || 'or_opposite');

  const orBars = sessionCandles.filter((c) => {
    const { minutes } = getIstParts(c.time);
    return minutes >= 9 * 60 + 15 && minutes < freezeMin;
  });

  const levelOrh = levels.find((l) => l.id === 'orh')?.price;
  const levelOrl = levels.find((l) => l.id === 'orl')?.price;

  const orh = orBars.length > 0
    ? Math.max(...orBars.map((c) => c.high))
    : (levelOrh ?? sessionCandles[0].high);
  const orl = orBars.length > 0
    ? Math.min(...orBars.map((c) => c.low))
    : (levelOrl ?? sessionCandles[0].low);
  const orMid = Number(((orh + orl) / 2).toFixed(2));

  const upperTrigger = Number((orh + bufferPts).toFixed(2));
  const lowerTrigger = Number((orl - bufferPts).toFixed(2));

  const [endH, endM] = String(p.permitted_entry_end || '11:30')
    .split(':')
    .map((x) => parseInt(x, 10) || 0);
  const cutoffMin = endH * 60 + endM;

  let signalBarIdx = -1;
  let signalDir: 'LONG' | 'SHORT' = 'LONG';

  for (let i = 0; i < sessionCandles.length; i++) {
    const c = sessionCandles[i];
    const prev = i > 0 ? sessionCandles[i - 1] : null;
    const { minutes } = getIstParts(c.time);
    if (minutes < freezeMin || minutes > cutoffMin) continue;

    const isMtfV2Plus =
      st.includes('orb_version2_') ||
      st.includes('orb_version2.') ||
      st.includes('orb_v2_') ||
      strat.id === 'strat_orb_version2_2' ||
      strat.id === 'strat_orb_version2_3';
    const isMtf = isMtfV2Plus || st.includes('orb_version2') || strat.id === 'strat_orb_version2';
    const maxExt = Number(p.max_entry_extension_points ?? 0);
    const minBody = Number(p.min_body_to_range_ratio ?? 0);
    const barRange = Math.max(0.01, c.high - c.low);
    const bodyOk = minBody <= 0 || Math.abs(c.close - c.open) / barRange >= minBody;
    const extLongOk = maxExt <= 0 || c.close - orh <= maxExt;
    const extShortOk = maxExt <= 0 || orl - c.close <= maxExt;

    const longCond = isMtfV2Plus
      ? (c.close > upperTrigger && c.close > c.open && bodyOk && extLongOk && (prev ? c.close > prev.high : true))
      : isMtf
        ? (c.close > upperTrigger && c.close > c.open)
        : (c.close > upperTrigger);
    const shortCond = isMtfV2Plus
      ? (c.close < lowerTrigger && c.close < c.open && bodyOk && extShortOk && (prev ? c.close < prev.low : true))
      : isMtf
        ? (c.close < lowerTrigger && c.close < c.open)
        : (c.close < lowerTrigger);

    if (longCond && strat.direction !== 'short_only') {
      signalBarIdx = i;
      signalDir = 'LONG';
      break;
    }
    if (shortCond && strat.direction !== 'long_only') {
      signalBarIdx = i;
      signalDir = 'SHORT';
      break;
    }
  }

  if (signalBarIdx !== -1) {
    const sigBar = sessionCandles[signalBarIdx];
    const nextBar = sessionCandles[Math.min(sessionCandles.length - 1, signalBarIdx + 1)];
    const entryPrice = Number((signalBarIdx + 1 < sessionCandles.length ? nextBar.open : sigBar.close).toFixed(2));
    let stopLoss: number;
    if (slType === 'or_midpoint') {
      stopLoss = orMid;
    } else if (slType === 'fixed_points') {
      const pts = Number(p.stop_loss_points ?? 35);
      stopLoss = signalDir === 'LONG' ? entryPrice - pts : entryPrice + pts;
    } else {
      stopLoss = signalDir === 'LONG' ? orl - structBuf : orh + structBuf;
    }
    stopLoss = Number(stopLoss.toFixed(2));
    const riskPoints = Number(Math.max(5, Math.abs(entryPrice - stopLoss)).toFixed(2));
    const rewardPoints = Number((riskPoints * rr).toFixed(2));
    const target = Number((signalDir === 'LONG' ? entryPrice + rewardPoints : entryPrice - rewardPoints).toFixed(2));
    const { timeStr } = getIstParts(sigBar.time);

    return {
      id: `setup_${strat.id}_${latestDate}`,
      strategyId: strat.id,
      strategyName: strat.name,
      strategyType: strat.strategy_type,
      sessionDate: latestDate,
      direction: signalDir,
      hasSignal: true,
      signalTime: sigBar.time,
      entryTime: nextBar.time,
      entryPrice,
      stopLoss,
      target,
      riskPoints,
      rewardPoints,
      rrRatio: rr,
      orh,
      orl,
      orMid,
      reason: `${signalDir} ORB Triggered at ${timeStr} IST (${signalDir === 'LONG' ? `> ORH ₹${orh.toFixed(1)}` : `< ORL ₹${orl.toFixed(1)}`})`,
      statusNote: 'Live session breakout confirmed — Confirm to lock bold overlay or Skip',
    };
  }

  // No breakout yet: show nearest breakout trigger as prospective Ghost setup
  const lastBar = sessionCandles[sessionCandles.length - 1];
  const distToHigh = Math.abs(upperTrigger - lastBar.close);
  const distToLow = Math.abs(lastBar.close - lowerTrigger);
  const projDir: 'LONG' | 'SHORT' = distToHigh <= distToLow ? 'LONG' : 'SHORT';
  const entryPrice = projDir === 'LONG' ? upperTrigger : lowerTrigger;
  const stopLoss = Number(
    (slType === 'or_midpoint'
      ? orMid
      : projDir === 'LONG'
        ? orl - structBuf
        : orh + structBuf
    ).toFixed(2),
  );
  const riskPoints = Number(Math.max(5, Math.abs(entryPrice - stopLoss)).toFixed(2));
  const rewardPoints = Number((riskPoints * rr).toFixed(2));
  const target = Number((projDir === 'LONG' ? entryPrice + rewardPoints : entryPrice - rewardPoints).toFixed(2));

  return {
    id: `setup_${strat.id}_${latestDate}`,
    strategyId: strat.id,
    strategyName: strat.name,
    strategyType: strat.strategy_type,
    sessionDate: latestDate,
    direction: projDir,
    hasSignal: false,
    signalTime: lastBar.time,
    entryTime: lastBar.time,
    entryPrice,
    stopLoss,
    target,
    riskPoints,
    rewardPoints,
    rrRatio: rr,
    orh,
    orl,
    orMid,
    reason: `Watching ${projDir} Breakout Level @ ₹${entryPrice.toLocaleString('en-IN')} (OR: ₹${orl.toFixed(1)}–₹${orh.toFixed(1)})`,
    statusNote: 'No confirmed breakout in window — showing Ghost trigger levels',
  };
}
