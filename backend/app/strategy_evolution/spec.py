"""Locked Domain Specifications, Anti-Overfitting Governance Gates, Failure Taxonomy & 24-D PIT Context Schema
for Market Lab's 4-Domain Strategy Evolution Lab.

STRICT SCIENTIFIC GUARANTEES:
1. Four isolated domain namespaces (`INDEX_FNO`, `EQUITY_SWING`, `NSE_SWING_ENGINE`, `MULTIBAGGER`) —
   separate champions, separate sealed holdouts, separate trial counters, separate cost/tax models.
2. Sealed holdouts are NEVER touched during optimization or hypothesis generation.
3. Minimum sample floor `MIN_CLUSTER_SAMPLE = 30` before any failure/success cluster can trigger a
   hypothesis (small clusters <30 are explicitly flagged `SMALL_SAMPLE_UNRELIABLE`).
4. Every candidate is evaluated via chronological Walk-Forward OOS, Cost x 2 stress, Placebo/Benchmark
   excess, Deflated Sharpe Ratio (DSR), Benjamini-Hochberg FDR (q), and PBO.
5. Strictly read-only Upstox market data; zero live order execution.
"""
from __future__ import annotations

from datetime import date
from typing import Any

EVO_ENGINE_VERSION = "STRATEGY_EVOLUTION_LAB_V1.0"
MIN_CLUSTER_SAMPLE = 30  # Never propose rule mutations from tiny samples like 12/18!

VALID_DOMAINS: tuple[str, ...] = (
    "INDEX_FNO",
    "EQUITY_SWING",
    "NSE_SWING_ENGINE",
    "MULTIBAGGER",
)

DOMAIN_SPECS: dict[str, dict[str, Any]] = {
    "INDEX_FNO": {
        "domain": "INDEX_FNO",
        "label": "Index & F&O Backtesting",
        "short_label": "Index & F&O",
        "description": "Intraday & multi-timeframe NIFTY/BANKNIFTY Index + Options strategies (30 registered strategies + Options Lab).",
        "cost_model_label": "F&O / Synthetic Index (₹20/order + STT + Exch + GST + Slippage)",
        "is_start": date(2022, 1, 3),
        "is_end": date(2025, 6, 30),
        "oos_start": date(2025, 7, 1),
        "oos_end": date(2026, 6, 30),
        "sealed_holdout_start": date(2026, 7, 1),
        "sealed_holdout_end": date(2026, 12, 28),
        "gates": {
            "min_trades_is": 150,
            "min_trades_oos": 50,
            "min_net_expectancy_pct": 0.05,
            "min_profit_factor_oos": 1.15,
            "max_drawdown_pct": 18.0,
            "min_oos_to_is_ratio": 0.60,
            "min_dsr": 0.90,
            "max_bh_fdr_q": 0.10,
            "max_pbo": 0.15,
            "require_cost_2x_positive": True,
            "min_positive_wf_folds_pct": 65.0,
            "min_shadow_sessions_for_live_cert": 20,
        },
    },
    "EQUITY_SWING": {
        "domain": "EQUITY_SWING",
        "label": "Equity Swing (40-Strategy Registry)",
        "short_label": "Equity Swing",
        "description": "Cash-equity multi-day swing strategies across the 40-Strategy Registry (18 Entry, 6 Setup, 5 Filter, 5 Allocator, 2 Regime).",
        "cost_model_label": "Zerodha CNC Cash Delivery (STT 0.1% each side + Stamp + DP + Slippage)",
        "is_start": date(2022, 1, 3),
        "is_end": date(2025, 6, 30),
        "oos_start": date(2025, 7, 1),
        "oos_end": date(2026, 6, 30),
        "sealed_holdout_start": date(2026, 7, 1),
        "sealed_holdout_end": date(2026, 12, 28),
        "gates": {
            "min_trades_is": 120,
            "min_trades_oos": 40,
            "min_net_expectancy_pct": 0.15,
            "min_profit_factor_oos": 1.20,
            "max_drawdown_pct": 20.0,
            "min_oos_to_is_ratio": 0.60,
            "min_dsr": 0.90,
            "max_bh_fdr_q": 0.10,
            "max_pbo": 0.15,
            "require_cost_2x_positive": True,
            "min_positive_wf_folds_pct": 65.0,
            "min_shadow_sessions_for_live_cert": 20,
        },
    },
    "NSE_SWING_ENGINE": {
        "domain": "NSE_SWING_ENGINE",
        "label": "NSE Swing Engine Backtester",
        "short_label": "NSE Swing Lab",
        "description": "1–5 session NSE 501-stock CNC Swing Backtester & Quant Research Factory (15m + 1D + Delivery + 412 Events + 72 Patterns). Frozen v3.0 untouched.",
        "cost_model_label": "NSE_CASH_COST_V1.0 (Primary Zerodha CNC · Secondary Upstox CNC)",
        "is_start": date(2023, 11, 10),
        "is_end": date(2025, 9, 30),
        "oos_start": date(2025, 10, 1),
        "oos_end": date(2026, 6, 30),
        "sealed_holdout_start": date(2026, 7, 1),
        "sealed_holdout_end": date(2026, 12, 18),
        "gates": {
            "min_trades_is": 300,
            "min_trades_oos": 100,
            "min_net_expectancy_pct": 0.10,
            "min_profit_factor_oos": 1.15,
            "max_drawdown_pct": 18.0,
            "min_oos_to_is_ratio": 0.60,
            "min_dsr": 0.95,
            "max_bh_fdr_q": 0.10,
            "max_pbo": 0.10,
            "require_cost_2x_positive": True,
            "min_positive_wf_folds_pct": 70.0,
            "min_shadow_sessions_for_live_cert": 40,
        },
    },
    "MULTIBAGGER": {
        "domain": "MULTIBAGGER",
        "label": "Multibagger Lab (5Y Wealth Creation)",
        "short_label": "Multibagger 5Y",
        "description": "Long-term 5-year NSE Mainboard wealth-creation strategies (4,431 entities incl. 1,180 delisted, BhavCopy-exact PIT financials, CFO, Debt, Shareholding, Governance). Frozen V1/V2 cohorts untouched.",
        "cost_model_label": "Zerodha CNC + Indian Post-Jul-2024 LTCG (12.5% >₹1.25L) / STCG (20%) Tax",
        "is_start": date(2016, 1, 1),
        "is_end": date(2021, 1, 1),
        "oos_start": date(2018, 6, 5),
        "oos_end": date(2026, 12, 22),
        "sealed_holdout_start": date(2026, 12, 24),
        "sealed_holdout_end": date(2031, 12, 24),
        "gates": {
            "min_trades_is": 30,
            "min_trades_oos": 30,
            "min_net_expectancy_pct": 10.0,
            "min_profit_factor_oos": 1.35,
            "max_drawdown_pct": 35.0,
            "min_oos_to_is_ratio": 0.60,
            "min_dsr": 0.85,
            "max_bh_fdr_q": 0.10,
            "max_pbo": 0.20,
            "require_cost_2x_positive": True,
            "min_positive_wf_folds_pct": 50.0,
            "min_shadow_sessions_for_live_cert": 60,
            "min_non_seen_wf_windows_passing": 2,
        },
    },
}

# Mutually exclusive 18-cause Failure & Success Attribution Taxonomy (covers all 4 domains!)
FAILURE_TAXONOMY: dict[str, dict[str, str]] = {
    "ADVERSE_INDEX_REGIME": {
        "label": "Adverse Broad Index Regime",
        "category": "REGIME",
        "description": "Entry occurred while NIFTY 50 / NIFTY 500 was in a bearish trend or below 20/50 baseline.",
    },
    "HIGH_VIX_VOLATILITY_SHOCK": {
        "label": "Elevated India VIX / Volatility Shock",
        "category": "REGIME",
        "description": "India VIX elevated (>18) or sudden volatility spike caused whipsaw stop-out.",
    },
    "WEAK_MARKET_BREADTH": {
        "label": "Weak Market Breadth",
        "category": "REGIME",
        "description": "Broad NSE universe breadth was weak (<40% advancing/above trend) during long setup.",
    },
    "WEAK_SECTOR_RS": {
        "label": "Weak Stock / Sector Relative Strength",
        "category": "SELECTION",
        "description": "Stock was underperforming its sector or NIFTY 500 prior to entry.",
    },
    "LATE_EXTENDED_ENTRY": {
        "label": "Late / Chased Extended Entry",
        "category": "TIMING",
        "description": "Entry fired far from trigger/VWAP/support or late in the intraday session with poor reward-to-risk.",
    },
    "LOW_VOLUME_FAKE_BREAKOUT": {
        "label": "Low Volume / Unconfirmed Breakout",
        "category": "MICROSTRUCTURE",
        "description": "Volume or delivery participation at entry was below baseline; breakout failed quickly.",
    },
    "STOP_TOO_TIGHT_REBOUNDED": {
        "label": "Stop Too Tight / Rebounded After Exit",
        "category": "EXIT_DESIGN",
        "description": "Trade hit stop-loss or tight MFE/MAE noise before moving favorably.",
    },
    "NO_FOLLOW_THROUGH_DECAY": {
        "label": "No Follow-Through / Time Decay",
        "category": "EXIT_DESIGN",
        "description": "Position stalled with minimal MFE and exited via time-stop or small drift loss.",
    },
    "GAVE_BACK_LARGE_MFE": {
        "label": "Profit Giveback (Large MFE -> Loss)",
        "category": "EXIT_DESIGN",
        "description": "Trade reached substantial unrealized profit (MFE >= 1.0R or +4%) before reversing into a loss.",
    },
    "GAP_THROUGH_STOP": {
        "label": "Overnight Gap Through Stop / Circuit",
        "category": "EXECUTION",
        "description": "Adverse overnight gap or circuit move breached planned stop risk.",
    },
    "COST_FRICTION_DRAG": {
        "label": "Gross Profit Turned Loss by Costs/Slippage",
        "category": "COSTS",
        "description": "Trade was gross-positive before fees/taxes/slippage, but Indian statutory charges + slippage flipped it negative.",
    },
    "CORPORATE_EVENT_SHOCK": {
        "label": "Corporate Event / Earnings Shock",
        "category": "EVENT",
        "description": "Quarterly results, board meeting, M&A, or regulatory announcement occurred within ±3 sessions of entry.",
    },
    "BEARISH_CHART_PATTERN_CONFLICT": {
        "label": "Conflicting Bearish Chart Structure",
        "category": "STRUCTURE",
        "description": "Active confirmed bearish chart pattern or overhead S/R wall conflicted with long entry.",
    },
    "INSTITUTIONAL_FII_DISTRIBUTION": {
        "label": "Institutional / Delivery Distribution",
        "category": "FLOW",
        "description": "FII/DII net derivatives positioning or delivery flow signaled distribution against trade direction.",
    },
    "RISK_BUDGET_SKIP": {
        "label": "Skipped — Risk Budget / Lot-Size Constraint",
        "category": "SKIPPED_SIGNAL",
        "description": "Valid signal could not be taken because 1-lot risk exceeded configured capital risk budget.",
    },
    "FUNDAMENTAL_THESIS_BROKEN": {
        "label": "Fundamental Thesis Deterioration",
        "category": "FUNDAMENTAL",
        "description": "Quarterly revenue contraction, margin collapse, cash-flow divergence, or governance shock broke thesis.",
    },
    "OVER_TURNOVER_EARLY_EXIT": {
        "label": "Premature Single-Quarter Exit",
        "category": "EXIT_DESIGN",
        "description": "Long-term holding exited on single-quarter noise before compounding thesis played out.",
    },
    "NORMAL_VARIANCE_LOSS": {
        "label": "Normal Statistical Variance (Clean Rules)",
        "category": "VARIANCE",
        "description": "Market context, structure, volume, and costs were normal; residual loss is expected trading variance.",
    },
    "CLEAN_ALPHA_WIN": {
        "label": "Clean Rule-Aligned Winner",
        "category": "SUCCESS",
        "description": "Winning trade aligned with positive market regime, flow, and target execution.",
    },
}

# Canonical 24-D Point-in-Time Context Feature Schema (used for k-NN Pattern Memory & Failure Slicing!)
PIT_CONTEXT_VECTOR_KEYS: tuple[str, ...] = (
    "nifty_trend_score",            # -1 bearish .. +1 bullish
    "nifty_ret_5d_pct",             # NIFTY 5D return %
    "nifty_ret_20d_pct",            # NIFTY 20D return %
    "india_vix_level",              # India VIX at entry
    "market_breadth_pct",           # % universe above trend / advancing
    "sector_rs_20d_pct",            # Sector/stock 20D relative strength vs index
    "stock_rs_5d_pct",              # Stock 5D RS vs index
    "volume_ratio_20d",             # Entry bar volume / 20-bar avg volume
    "delivery_pct",                 # Latest NSE delivery % (equities)
    "dist_from_52w_high_pct",       # Distance from 52W high %
    "dist_from_sr_resistance_pct",  # Distance to nearest overhead resistance %
    "entry_hour_ist",               # Intraday entry hour in IST (9.25..15.5)
    "direction_sign",               # +1 LONG, -1 SHORT
    "active_bull_patterns_count",   # Confirmed bullish chart patterns <= entry
    "active_bear_patterns_count",   # Confirmed bearish chart patterns <= entry
    "days_to_nearest_event",        # Abs trading days to nearest corporate event (capped at 30)
    "event_historical_abn_ret_pct", # Same-stock learned T0..T+5 abnormal return for nearby event
    "fii_net_index_fut_zscore",     # FII derivatives positioning z-score
    "in_mwpl_ban",                  # 1.0 if F&O MWPL ban else 0.0
    "pit_pe_ratio",                 # BhavCopy-exact unadjusted PIT P/E (capped 0..100)
    "pit_rev_yoy_pct",              # PIT YoY revenue growth %
    "pit_opm_yoy_bps",              # PIT YoY operating margin change bps
    "pit_debt_to_equity",           # PIT Debt/Equity
    "pit_promoter_1y_delta_pct",    # PIT 1Y promoter stake change %
)
