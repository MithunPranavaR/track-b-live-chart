"""ORB Quantitative Research Programme — Full Experimental, Counterfactual & Walk-Forward Runner.

Executes the structured quantitative research programme across all five ORB v2 research strategies
independently, benchmarked against frozen controls `OrbVersion2Strategy` (v0.2) and `OrbVersion2_2Strategy` (v2.2).

Frozen Benchmark Environment:
- Instrument: NSE_INDEX|Nifty 50 (NIFTY 50)
- Timeframes: 30m HTF setup -> 15m LTF confirmation & execution, 09:15-09:30 IST OR
- Period: 2022-01-03 to 2026-11-06 (1,202 sessions)
- Capital: INR 10,00,000, Sizing: 1.0% cash risk (lot_size=25, initial_capital base)
- Target R:R: 1.5R, Slippage: 1.0 pt/side, Brokerage: INR 20/order
- Collision policy: conservative_stop_first, Max trades/day: 1

Outputs written to `backend/research_outputs/`:
1. `orb_experiment_configurations.json`
2. `orb_ablation_matrix.csv`
3. `orb_counterfactual_rejections.csv`
4. `orb_benchmark_trades_candidates.csv`
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import inspect
import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.schemas.market import BacktestConfig, BacktestRunOut, CostModel  # noqa: E402
from app.services.backtester import run_backtest_simulation  # noqa: E402
from app.services.market_data import get_historical_candles_coalesced, shutdown_market_data  # noqa: E402
from app.services.orb_research import (  # noqa: E402
    analyze_mfe_040r_reversals,
    compare_ablation_pair,
    evaluate_run_counterfactuals,
    summarize_orb_run,
)
from app.services.strategies import (  # noqa: E402
    OrbVersion2_2Strategy,
    OrbVersion2Strategy,
    OrbVersion2Strategy_ChartReveals,
    OrbVersion2Strategy_CodeFixes,
    OrbVersion2Strategy_DirectionalTiming,
    OrbVersion2Strategy_DirectionalTiming_WF1,
    OrbVersion2Strategy_FailedBreakouts,
    OrbVersion2Strategy_FailedBreakouts_WF1,
    OrbVersion2Strategy_v2_3,
    OrbVersion2Strategy_v2_3_Pruned_WF1,
)

IST = ZoneInfo("Asia/Kolkata")
START_DATE = date(2022, 1, 3)
END_DATE = date(2026, 11, 6)
INSTRUMENT_KEY = "NSE_INDEX|Nifty 50"
SYMBOL = "NIFTY 50"

STRATEGY_SPECS: dict[str, dict[str, Any]] = {
    "v0_2": {
        "id": "strat_orb_version2",
        "name": "ORB Multi-Timeframe v0.2 (HTF Setup / LTF Entry)",
        "cls": OrbVersion2Strategy,
        "base_params": {"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5},
    },
    "v2_2": {
        "id": "strat_orb_version2_2",
        "name": "ORB Multi-Timeframe v2.2 (Chronological HTF/LTF + Prev-Extreme)",
        "cls": OrbVersion2_2Strategy,
        "base_params": {"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5},
    },
    "failed_breakouts": {
        "id": "strat_orb_v2_failed_breakouts",
        "name": "ORB v2 Research 1 — FailedBreakouts",
        "cls": OrbVersion2Strategy_FailedBreakouts,
        "base_params": {"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5},
    },
    "chart_reveals": {
        "id": "strat_orb_v2_chart_reveals",
        "name": "ORB v2 Research 2 — ChartReveals",
        "cls": OrbVersion2Strategy_ChartReveals,
        "base_params": {"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5},
    },
    "directional_timing": {
        "id": "strat_orb_v2_directional_timing",
        "name": "ORB v2 Research 3 — DirectionalTiming",
        "cls": OrbVersion2Strategy_DirectionalTiming,
        "base_params": {"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5},
    },
    "code_fixes": {
        "id": "strat_orb_v2_code_fixes",
        "name": "ORB v2 Research 4 — CodeFixes",
        "cls": OrbVersion2Strategy_CodeFixes,
        "base_params": {"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5},
    },
    "v2_3": {
        "id": "strat_orb_version2_3",
        "name": "ORB Multi-Timeframe v2.3",
        "cls": OrbVersion2Strategy_v2_3,
        "base_params": {"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5},
    },
}


def verify_control_immutability() -> dict[str, str]:
    h02 = hashlib.sha256(inspect.getsource(OrbVersion2Strategy).encode()).hexdigest()
    h22 = hashlib.sha256(inspect.getsource(OrbVersion2_2Strategy).encode()).hexdigest()
    assert h02 == "0ccb22a2f2c44576bcd5990af4f676cf1cf9b02595bfa9d7e6b43e24e05eeb83", f"v0.2 hash mismatch: {h02}"
    assert h22 == "4deacfe647bbe417b3aa7d12c50bb67e560ce66b1dc80ac7f6c37653f60ac771", f"v2.2 hash mismatch: {h22}"
    src_files = {
        "strategies_py_sha256": BACKEND_DIR / "app" / "services" / "strategies.py",
        "backtester_py_sha256": BACKEND_DIR / "app" / "services" / "backtester.py",
        "orb_research_py_sha256": BACKEND_DIR / "app" / "services" / "orb_research.py",
        "runner_py_sha256": Path(__file__).resolve(),
    }
    file_hashes = {
        k: hashlib.sha256(p.read_bytes()).hexdigest()
        for k, p in src_files.items()
    }
    return {
        "OrbVersion2Strategy_sha256": h02,
        "OrbVersion2_2Strategy_sha256": h22,
        **file_hashes,
    }


def build_frozen_config(execution_model: str = "synthetic_index") -> BacktestConfig:
    return BacktestConfig(
        initial_capital=1_000_000.0,
        sizing_type="risk_pct",
        sizing_value=1.0,
        capital_base="initial_capital",
        lot_size=25,
        skip_if_exceeds_risk_budget=True,
        slippage_points=1.0,
        target_rr=1.5,
        execution_model=execution_model,  # type: ignore[arg-type]
        point_value=1.0,
        cost_model=CostModel(brokerage_per_order=20.0),
        collision_policy="conservative_stop_first",
        max_trades_per_day=1,
        enable_failed_breakout_exit=True,
        failed_breakout_confirmation_bars=1,
        enable_no_follow_through_exit=True,
        no_follow_through_bars=6,
        no_follow_through_min_r=0.25,
        intraday_squareoff=True,
        max_holding_bars=60,
    )


async def load_frozen_candles() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    try:
        (ltf_15m, _), (htf_30m, _) = await asyncio.gather(
            get_historical_candles_coalesced(INSTRUMENT_KEY, "15m", START_DATE, END_DATE, upstox_client=None),
            get_historical_candles_coalesced(INSTRUMENT_KEY, "30m", START_DATE, END_DATE, upstox_client=None),
        )
        return [dict(c) for c in ltf_15m], [dict(c) for c in htf_30m]
    finally:
        await shutdown_market_data()


def build_experiment_plan() -> list[dict[str, Any]]:
    """Construct all Baseline and Single-Parameter Experimental runs across all 5 research strategies."""
    exps: list[dict[str, Any]] = [
        # Immutable Controls
        {"code": "CTRL-V02", "family": "controls", "strat_key": "v0_2", "tier": "control", "group": "0.0_Control", "desc": "Frozen ORB v0.2 baseline", "overrides": {}, "ref_code": None},
        {"code": "CTRL-V22", "family": "controls", "strat_key": "v2_2", "tier": "control", "group": "0.0_Control", "desc": "Frozen ORB v2.2 baseline", "overrides": {}, "ref_code": "CTRL-V02"},

        # =====================================================================
        # STRATEGY 1: FailedBreakouts
        # =====================================================================
        {"code": "S1-BASE", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "baseline", "group": "1.0_Baseline", "desc": "FailedBreakouts causal baseline", "overrides": {}, "ref_code": "CTRL-V22"},
        {"code": "S1-LEGACY-ATR", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "diagnostic", "group": "1.0_Causality", "desc": "Legacy open-bar ATR audit", "overrides": {"atr_causality_mode": "legacy_open_bar"}, "ref_code": "S1-BASE"},

        # Test 1.1 Confirmation Delay
        {"code": "FB-A", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.1_ConfirmDelay", "desc": "max_confirm_bars=1 (baseline)", "overrides": {"max_confirm_bars": 1}, "ref_code": "FB-C"},
        {"code": "FB-B", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.1_ConfirmDelay", "desc": "max_confirm_bars=2", "overrides": {"max_confirm_bars": 2}, "ref_code": "FB-C"},
        {"code": "FB-C", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.1_ConfirmDelay", "desc": "max_confirm_bars=3", "overrides": {"max_confirm_bars": 3}, "ref_code": "S1-BASE"},

        # Test 1.2 Candle Quality (Body-to-Range & Close Position)
        {"code": "FB-BODY-OFF", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.2_BodyRatio", "desc": "min_body_to_range_ratio=0.00 (unfiltered)", "overrides": {"min_body_to_range_ratio": 0.0}, "ref_code": "S1-BASE"},
        {"code": "FB-D", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.2_BodyRatio", "desc": "min_body_to_range_ratio=0.20", "overrides": {"min_body_to_range_ratio": 0.20}, "ref_code": "FB-BODY-OFF"},
        {"code": "FB-E", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.2_BodyRatio", "desc": "min_body_to_range_ratio=0.25", "overrides": {"min_body_to_range_ratio": 0.25}, "ref_code": "FB-BODY-OFF"},
        {"code": "FB-F", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.2_BodyRatio", "desc": "min_body_to_range_ratio=0.30 (baseline)", "overrides": {"min_body_to_range_ratio": 0.30}, "ref_code": "FB-BODY-OFF"},
        {"code": "FB-G", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.2_BodyRatio", "desc": "min_body_to_range_ratio=0.35", "overrides": {"min_body_to_range_ratio": 0.35}, "ref_code": "FB-BODY-OFF"},
        {"code": "FB-H", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.2_BodyRatio", "desc": "min_body_to_range_ratio=0.40", "overrides": {"min_body_to_range_ratio": 0.40}, "ref_code": "FB-BODY-OFF"},
        {"code": "CP-A", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.2_ClosePos", "desc": "min_close_position_pct=0.55", "overrides": {"min_close_position_pct": 0.55}, "ref_code": "S1-BASE"},
        {"code": "CP-B", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.2_ClosePos", "desc": "min_close_position_pct=0.65", "overrides": {"min_close_position_pct": 0.65}, "ref_code": "S1-BASE"},
        {"code": "CP-C", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.2_ClosePos", "desc": "min_close_position_pct=0.75", "overrides": {"min_close_position_pct": 0.75}, "ref_code": "S1-BASE"},
        {"code": "CP-D", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.2_ClosePos", "desc": "min_close_position_pct=0.85", "overrides": {"min_close_position_pct": 0.85}, "ref_code": "S1-BASE"},

        # Test 1.3 Breakout Buffer Calibration
        {"code": "BUF-A", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.3_Buffer", "desc": "2pt fixed, 0.00 ATR", "overrides": {"breakout_buffer_points": 2.0, "min_breakout_buffer_points": 2.0, "volatility_buffer_atr_mult": 0.0}, "ref_code": "S1-BASE"},
        {"code": "BUF-B", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.3_Buffer", "desc": "3pt fixed, 0.00 ATR (baseline)", "overrides": {"breakout_buffer_points": 3.0, "min_breakout_buffer_points": 3.0, "volatility_buffer_atr_mult": 0.0}, "ref_code": "BUF-A"},
        {"code": "BUF-C", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.3_Buffer", "desc": "max(3pt, 0.08 ATR)", "overrides": {"breakout_buffer_points": 3.0, "volatility_buffer_atr_mult": 0.08}, "ref_code": "BUF-B"},
        {"code": "BUF-D", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.3_Buffer", "desc": "max(3pt, 0.12 ATR)", "overrides": {"breakout_buffer_points": 3.0, "volatility_buffer_atr_mult": 0.12}, "ref_code": "BUF-B"},
        {"code": "BUF-E", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.3_Buffer", "desc": "max(3pt, 0.16 ATR)", "overrides": {"breakout_buffer_points": 3.0, "volatility_buffer_atr_mult": 0.16}, "ref_code": "BUF-B"},
        {"code": "BUF-F", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.3_Buffer", "desc": "max(3pt, 0.20 ATR)", "overrides": {"breakout_buffer_points": 3.0, "volatility_buffer_atr_mult": 0.20}, "ref_code": "BUF-B"},

        # Test 1.4 Acceptance (Version A vs Version B)
        {"code": "ACC-OPEN-OFF", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.4_Acceptance", "desc": "No next-open check", "overrides": {"require_next_open_outside_or": False, "max_entry_gap_atr_mult": 0.0}, "ref_code": "S1-BASE"},
        {"code": "ACC-VA", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.4_Acceptance", "desc": "Version A next-open outside OR (baseline)", "overrides": {"acceptance_mode": "version_a", "require_next_open_outside_or": True}, "ref_code": "ACC-OPEN-OFF"},
        {"code": "ACC-VB-UNBUF", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.4_Acceptance", "desc": "Version B 2-bar hold outside OR (unbuffered)", "overrides": {"acceptance_mode": "version_b", "hold_candle_require_buffer": False}, "ref_code": "S1-BASE"},
        {"code": "ACC-VB-BUF", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.4_Acceptance", "desc": "Version B 2-bar hold outside buffered OR", "overrides": {"acceptance_mode": "version_b", "hold_candle_require_buffer": True}, "ref_code": "S1-BASE"},

        # Test 1.5 Post-Entry Follow-Through / Continuation State Machine
        {"code": "FTF-A", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.5_Continuation", "desc": "mfe_only: 1 bar, 0.15R", "overrides": {"continuation_mode": "mfe_only", "continuation_window_bars": 1, "continuation_min_mfe_r": 0.15}, "ref_code": "S1-BASE"},
        {"code": "FTF-B", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.5_Continuation", "desc": "mfe_only: 2 bars, 0.15R", "overrides": {"continuation_mode": "mfe_only", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.15}, "ref_code": "S1-BASE"},
        {"code": "FTF-C", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.5_Continuation", "desc": "mfe_only: 2 bars, 0.20R", "overrides": {"continuation_mode": "mfe_only", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.20}, "ref_code": "S1-BASE"},
        {"code": "FTF-D", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.5_Continuation", "desc": "mfe_only: 2 bars, 0.25R", "overrides": {"continuation_mode": "mfe_only", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.25}, "ref_code": "S1-BASE"},
        {"code": "FTF-E", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.5_Continuation", "desc": "mfe_only: 3 bars, 0.25R", "overrides": {"continuation_mode": "mfe_only", "continuation_window_bars": 3, "continuation_min_mfe_r": 0.25}, "ref_code": "S1-BASE"},
        {"code": "FTF-F", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.5_Continuation", "desc": "mfe_only: 3 bars, 0.35R", "overrides": {"continuation_mode": "mfe_only", "continuation_window_bars": 3, "continuation_min_mfe_r": 0.35}, "ref_code": "S1-BASE"},
        {"code": "FTF-1", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.5_Continuation", "desc": "hold_protects_consolidation: 2b, 0.15R", "overrides": {"continuation_mode": "hold_protects_consolidation", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.15}, "ref_code": "S1-BASE"},
        {"code": "FTF-2", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.5_Continuation", "desc": "hold_protects_consolidation: 2b, 0.20R", "overrides": {"continuation_mode": "hold_protects_consolidation", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.20}, "ref_code": "S1-BASE"},
        {"code": "FTF-3", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.5_Continuation", "desc": "hold_protects_consolidation: 2b, 0.25R", "overrides": {"continuation_mode": "hold_protects_consolidation", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.25}, "ref_code": "S1-BASE"},
        {"code": "FTF-4", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.5_Continuation", "desc": "require_both_mfe_and_hold: 2b, 0.20R", "overrides": {"continuation_mode": "require_both_mfe_and_hold", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.20}, "ref_code": "S1-BASE"},
        {"code": "FTF-5", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.5_Continuation", "desc": "require_mfe_and_new_extreme: 2b, 0.20R", "overrides": {"continuation_mode": "require_mfe_and_new_extreme", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.20}, "ref_code": "S1-BASE"},
        {"code": "FTF-6", "family": "failed_breakouts", "strat_key": "failed_breakouts", "tier": "experimental", "group": "1.5_Continuation", "desc": "structural_hold: 2b", "overrides": {"continuation_mode": "structural_hold", "continuation_window_bars": 2}, "ref_code": "S1-BASE"},

        # =====================================================================
        # STRATEGY 2: ChartReveals
        # =====================================================================
        {"code": "S2-BASE", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "baseline", "group": "2.0_Baseline", "desc": "ChartReveals causal baseline", "overrides": {}, "ref_code": "CTRL-V22"},
        {"code": "S2-LEGACY-ATR", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "diagnostic", "group": "2.0_Causality", "desc": "Legacy open-bar ATR audit", "overrides": {"atr_causality_mode": "legacy_open_bar"}, "ref_code": "S2-BASE"},

        # Test 2.1 Stop-Loss Models (Clean Entry-Only without protection vs With Preset Protection)
        {"code": "SL-CLEAN-A", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.1_StopClean", "desc": "or_midpoint (no profit protection)", "overrides": {"stop_loss_mode": "or_midpoint", "enable_profit_protection": False}, "ref_code": "SL-CLEAN-B"},
        {"code": "SL-CLEAN-B", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.1_StopClean", "desc": "or_opposite (no profit protection)", "overrides": {"stop_loss_mode": "or_opposite", "enable_profit_protection": False}, "ref_code": "CTRL-V22"},
        {"code": "SL-CLEAN-C", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.1_StopClean", "desc": "htf_setup_candle_low_high (no protection)", "overrides": {"stop_loss_mode": "htf_setup_candle_low_high", "enable_profit_protection": False}, "ref_code": "SL-CLEAN-B"},
        {"code": "SL-CLEAN-D", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.1_StopClean", "desc": "atr 1.2x (no profit protection)", "overrides": {"stop_loss_mode": "atr", "atr_stop_mult": 1.2, "enable_profit_protection": False}, "ref_code": "SL-CLEAN-B"},
        {"code": "SL-CLEAN-E", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.1_StopClean", "desc": "hybrid [0.8, 1.8] ATR (no protection)", "overrides": {"stop_loss_mode": "hybrid", "hybrid_min_atr_mult": 0.8, "hybrid_max_atr_mult": 1.8, "enable_profit_protection": False}, "ref_code": "SL-CLEAN-B"},
        {"code": "SL-A", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.1_StopProtected", "desc": "or_midpoint (with protection, baseline)", "overrides": {"stop_loss_mode": "or_midpoint"}, "ref_code": "SL-B"},
        {"code": "SL-B", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.1_StopProtected", "desc": "or_opposite (with protection)", "overrides": {"stop_loss_mode": "or_opposite"}, "ref_code": "S2-BASE"},
        {"code": "SL-C", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.1_StopProtected", "desc": "htf_setup_candle_low_high (with protection)", "overrides": {"stop_loss_mode": "htf_setup_candle_low_high"}, "ref_code": "S2-BASE"},
        {"code": "SL-D", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.1_StopProtected", "desc": "atr 1.2x (with protection)", "overrides": {"stop_loss_mode": "atr", "atr_stop_mult": 1.2}, "ref_code": "S2-BASE"},
        {"code": "SL-E", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.1_StopProtected", "desc": "hybrid [0.8, 1.8] ATR (with protection)", "overrides": {"stop_loss_mode": "hybrid", "hybrid_min_atr_mult": 0.8, "hybrid_max_atr_mult": 1.8}, "ref_code": "S2-BASE"},

        # Test 2.2 Early Profit Protection Calibration
        {"code": "PP-A", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.2_RiskCut", "desc": "0.30R -> -0.25R", "overrides": {"profit_protect_activation_r": 0.30, "profit_protect_stop_r": -0.25}, "ref_code": "WD-NONE"},
        {"code": "PP-B", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.2_RiskCut", "desc": "0.40R -> -0.25R", "overrides": {"profit_protect_activation_r": 0.40, "profit_protect_stop_r": -0.25}, "ref_code": "WD-NONE"},
        {"code": "PP-C", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.2_RiskCut", "desc": "0.40R -> -0.35R", "overrides": {"profit_protect_activation_r": 0.40, "profit_protect_stop_r": -0.35}, "ref_code": "WD-NONE"},
        {"code": "PP-D", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.2_RiskCut", "desc": "0.40R -> -0.45R (baseline)", "overrides": {"profit_protect_activation_r": 0.40, "profit_protect_stop_r": -0.45}, "ref_code": "WD-NONE"},
        {"code": "PP-E", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.2_RiskCut", "desc": "0.50R -> -0.25R", "overrides": {"profit_protect_activation_r": 0.50, "profit_protect_stop_r": -0.25}, "ref_code": "WD-NONE"},
        {"code": "BE-A", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.2_Breakeven", "desc": "Breakeven @ 0.50R", "overrides": {"profit_protect_breakeven_r": 0.50}, "ref_code": "WD-NONE"},
        {"code": "BE-B", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.2_Breakeven", "desc": "Breakeven @ 0.60R", "overrides": {"profit_protect_breakeven_r": 0.60}, "ref_code": "WD-NONE"},
        {"code": "BE-C", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.2_Breakeven", "desc": "Breakeven @ 0.75R (baseline)", "overrides": {"profit_protect_breakeven_r": 0.75}, "ref_code": "WD-NONE"},
        {"code": "BE-D", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.2_Breakeven", "desc": "Breakeven @ 0.90R", "overrides": {"profit_protect_breakeven_r": 0.90}, "ref_code": "WD-NONE"},
        {"code": "TR-A", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.2_SwingTrail", "desc": "Swing trail @ 0.75R", "overrides": {"swing_trail_activation_r": 0.75}, "ref_code": "WD-NONE"},
        {"code": "TR-B", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.2_SwingTrail", "desc": "Swing trail @ 0.90R (baseline)", "overrides": {"swing_trail_activation_r": 0.90}, "ref_code": "WD-NONE"},
        {"code": "TR-C", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.2_SwingTrail", "desc": "Swing trail @ 1.10R", "overrides": {"swing_trail_activation_r": 1.10}, "ref_code": "WD-NONE"},
        {"code": "TR-D", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.2_SwingTrail", "desc": "Swing trail @ 1.30R", "overrides": {"swing_trail_activation_r": 1.30}, "ref_code": "WD-NONE"},

        # Test 2.3 Winner Destruction Check (Stage Isolation)
        {"code": "WD-NONE", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.3_WinnerDestruct", "desc": "No profit protection", "overrides": {"enable_profit_protection": False}, "ref_code": "S2-BASE"},
        {"code": "WD-RC-ONLY", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.3_WinnerDestruct", "desc": "Only 0.40R risk-cut (-0.45R)", "overrides": {"enable_profit_protection": True, "enable_protect_stage_risk_cut": True, "enable_protect_stage_breakeven": False, "enable_protect_stage_swing_trail": False, "enable_protect_stage_profit_lock": False}, "ref_code": "WD-NONE"},
        {"code": "WD-BE-ONLY", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.3_WinnerDestruct", "desc": "Only 0.75R breakeven", "overrides": {"enable_profit_protection": True, "enable_protect_stage_risk_cut": False, "enable_protect_stage_breakeven": True, "enable_protect_stage_swing_trail": False, "enable_protect_stage_profit_lock": False}, "ref_code": "WD-NONE"},
        {"code": "WD-SWING-ONLY", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.3_WinnerDestruct", "desc": "Only 0.90R swing trail", "overrides": {"enable_profit_protection": True, "enable_protect_stage_risk_cut": False, "enable_protect_stage_breakeven": False, "enable_protect_stage_swing_trail": True, "enable_protect_stage_profit_lock": False}, "ref_code": "WD-NONE"},
        {"code": "WD-LOCK-OFF", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.3_WinnerDestruct", "desc": "RC + BE + Swing (disable 1.0R lock)", "overrides": {"enable_protect_stage_profit_lock": False}, "ref_code": "WD-NONE"},

        # Test 2.4 Acceptance, Continuation & Direction on ChartReveals
        {"code": "CR-OPEN-OFF", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.4_Acceptance", "desc": "Disable next-open outside OR", "overrides": {"require_next_open_outside_or": False}, "ref_code": "S2-BASE"},
        {"code": "CR-OPEN-BUF", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.4_Acceptance", "desc": "Buffered next-open + 0.75 ATR gap cap", "overrides": {"next_open_check_with_buffer": True, "max_entry_gap_atr_mult": 0.75}, "ref_code": "S2-BASE"},
        {"code": "CR-BODY-25", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.4_Acceptance", "desc": "Add body_to_range >= 0.25", "overrides": {"min_body_to_range_ratio": 0.25}, "ref_code": "S2-BASE"},
        {"code": "CR-FTF-C", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.4_Continuation", "desc": "mfe_only: 2b, 0.20R", "overrides": {"continuation_mode": "mfe_only", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.20}, "ref_code": "S2-BASE"},
        {"code": "CR-FTF-2", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.4_Continuation", "desc": "hold_protects_consolidation: 2b, 0.20R", "overrides": {"continuation_mode": "hold_protects_consolidation", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.20}, "ref_code": "S2-BASE"},
        {"code": "CR-LONG-ONLY", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.4_Direction", "desc": "LONG_ONLY", "overrides": {"direction": "LONG_ONLY"}, "ref_code": "S2-BASE"},
        {"code": "CR-SHORT-ONLY", "family": "chart_reveals", "strat_key": "chart_reveals", "tier": "experimental", "group": "2.4_Direction", "desc": "SHORT_ONLY", "overrides": {"direction": "SHORT_ONLY"}, "ref_code": "S2-BASE"},

        # =====================================================================
        # STRATEGY 3: DirectionalTiming
        # =====================================================================
        {"code": "S3-BASE", "family": "directional_timing", "strat_key": "directional_timing", "tier": "baseline", "group": "3.0_Baseline", "desc": "DirectionalTiming causal baseline (DT-D)", "overrides": {}, "ref_code": "CTRL-V22"},
        {"code": "S3-LEGACY-ATR", "family": "directional_timing", "strat_key": "directional_timing", "tier": "diagnostic", "group": "3.0_Causality", "desc": "Legacy open-bar ATR audit", "overrides": {"atr_causality_mode": "legacy_open_bar"}, "ref_code": "S3-BASE"},

        # Test 3.1 Entry-Time Window Validation & Neighbouring Windows
        {"code": "DT-A", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.1_TimeWindows", "desc": "No blocked windows (cutoff 11:30)", "overrides": {"blocked_entry_windows": [], "permitted_entry_end": "11:30"}, "ref_code": "S3-BASE"},
        {"code": "DT-B", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.1_TimeWindows", "desc": "Block 10:25-11:05 only (cutoff 11:30)", "overrides": {"blocked_entry_windows": [("10:25", "11:05")], "permitted_entry_end": "11:30"}, "ref_code": "DT-A"},
        {"code": "DT-C", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.1_TimeWindows", "desc": "Block 11:25-11:35 only (cutoff 11:30)", "overrides": {"blocked_entry_windows": [("11:25", "11:35")], "permitted_entry_end": "11:30"}, "ref_code": "DT-A"},
        {"code": "DT-D", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.1_TimeWindows", "desc": "Block both + 11:20 cutoff (baseline)", "overrides": {}, "ref_code": "DT-A"},
        {"code": "DT-E", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.1_TimeWindows", "desc": "Only 10:15 window", "overrides": {"allowed_entry_windows": [("10:10", "10:20")], "blocked_entry_windows": [], "permitted_entry_end": "11:30"}, "ref_code": "DT-A"},
        {"code": "DT-F", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.1_TimeWindows", "desc": "Only 11:15 window", "overrides": {"allowed_entry_windows": [("11:10", "11:20")], "blocked_entry_windows": [], "permitted_entry_end": "11:30"}, "ref_code": "DT-A"},
        {"code": "DT-G", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.1_TimeWindows", "desc": "Broad 09:45-11:30 window", "overrides": {"allowed_entry_windows": [("09:45", "11:30")], "blocked_entry_windows": [], "permitted_entry_end": "11:30"}, "ref_code": "DT-A"},
        {"code": "DT-N1", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.1_NeighbourWindows", "desc": "Continuous 10:00-10:30", "overrides": {"allowed_entry_windows": [("10:00", "10:30")], "blocked_entry_windows": [], "permitted_entry_end": "11:30"}, "ref_code": "DT-A"},
        {"code": "DT-N2", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.1_NeighbourWindows", "desc": "Continuous 10:00-10:45", "overrides": {"allowed_entry_windows": [("10:00", "10:45")], "blocked_entry_windows": [], "permitted_entry_end": "11:30"}, "ref_code": "DT-A"},
        {"code": "DT-N3", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.1_NeighbourWindows", "desc": "Continuous 10:15-10:45", "overrides": {"allowed_entry_windows": [("10:15", "10:45")], "blocked_entry_windows": [], "permitted_entry_end": "11:30"}, "ref_code": "DT-A"},
        {"code": "DT-N4", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.1_NeighbourWindows", "desc": "Continuous 10:45-11:30", "overrides": {"allowed_entry_windows": [("10:45", "11:30")], "blocked_entry_windows": [], "permitted_entry_end": "11:30"}, "ref_code": "DT-A"},
        {"code": "DT-CUT-1100", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.1_NeighbourWindows", "desc": "Continuous morning cutoff <= 11:00", "overrides": {"blocked_entry_windows": [], "permitted_entry_end": "11:00"}, "ref_code": "DT-A"},

        # Test 3.2 Opening Range Width Regimes
        {"code": "OR-A", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.2_ORWidth", "desc": "No OR width filter", "overrides": {"min_or_width_points": 0.0, "max_or_width_points": 0.0}, "ref_code": "S3-BASE"},
        {"code": "OR-B", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.2_ORWidth", "desc": "OR width [20, 130] pts", "overrides": {"min_or_width_points": 20.0, "max_or_width_points": 130.0}, "ref_code": "OR-A"},
        {"code": "OR-C", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.2_ORWidth", "desc": "OR width [25, 120] pts (baseline)", "overrides": {"min_or_width_points": 25.0, "max_or_width_points": 120.0}, "ref_code": "OR-A"},
        {"code": "OR-D", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.2_ORWidth", "desc": "OR width [30, 110] pts", "overrides": {"min_or_width_points": 30.0, "max_or_width_points": 110.0}, "ref_code": "OR-A"},
        {"code": "OR-E", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.2_ORWidth", "desc": "ATR-normalised OR [0.60, 3.20] ATR", "overrides": {"min_or_width_points": 0.0, "max_or_width_points": 0.0, "min_or_atr_ratio": 0.60, "max_or_atr_ratio": 3.20}, "ref_code": "OR-A"},
        {"code": "OR-F", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.2_ORWidth", "desc": "ATR-normalised OR [0.50, 4.00] ATR", "overrides": {"min_or_width_points": 0.0, "max_or_width_points": 0.0, "min_or_atr_ratio": 0.50, "max_or_atr_ratio": 4.00}, "ref_code": "OR-A"},

        # Test 3.3 Trend Filter
        {"code": "EMA-A", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.3_TrendEMA", "desc": "No EMA trend filter (baseline)", "overrides": {"trend_filter_mode": "none"}, "ref_code": "S3-BASE"},
        {"code": "EMA-B", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.3_TrendEMA", "desc": "15m LTF EMA9/EMA21 + slope", "overrides": {"trend_filter_mode": "ltf_ema"}, "ref_code": "EMA-A"},
        {"code": "EMA-C", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.3_TrendEMA", "desc": "Completed 30m HTF EMA9/EMA21 + slope", "overrides": {"trend_filter_mode": "completed_htf_ema"}, "ref_code": "EMA-A"},

        # Test 3.4 Direction & Acceptance/Continuation
        {"code": "DT-LONG", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.4_Direction", "desc": "LONG_ONLY", "overrides": {"direction": "LONG_ONLY"}, "ref_code": "S3-BASE"},
        {"code": "DT-SHORT", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.4_Direction", "desc": "SHORT_ONLY", "overrides": {"direction": "SHORT_ONLY"}, "ref_code": "S3-BASE"},
        {"code": "DT-OPEN-OFF", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.4_Acceptance", "desc": "Disable next-open outside OR", "overrides": {"require_next_open_outside_or": False}, "ref_code": "S3-BASE"},
        {"code": "DT-OPEN-BUF", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.4_Acceptance", "desc": "Buffered next-open + 0.75 ATR gap cap", "overrides": {"next_open_check_with_buffer": True, "max_entry_gap_atr_mult": 0.75}, "ref_code": "S3-BASE"},
        {"code": "DT-FTF-2", "family": "directional_timing", "strat_key": "directional_timing", "tier": "experimental", "group": "3.4_Continuation", "desc": "hold_protects_consolidation: 2b, 0.20R", "overrides": {"continuation_mode": "hold_protects_consolidation", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.20}, "ref_code": "S3-BASE"},

        # =====================================================================
        # STRATEGY 4: CodeFixes
        # =====================================================================
        {"code": "S4-BASE", "family": "code_fixes", "strat_key": "code_fixes", "tier": "baseline", "group": "4.0_Baseline", "desc": "CodeFixes strict causal baseline", "overrides": {}, "ref_code": "CTRL-V22"},
        {"code": "S4-LEGACY-ATR", "family": "code_fixes", "strat_key": "code_fixes", "tier": "diagnostic", "group": "4.1_Causality", "desc": "Legacy open-bar ATR audit", "overrides": {"atr_causality_mode": "legacy_open_bar"}, "ref_code": "S4-BASE"},

        # Test 4.1 ATR Breakout Buffer Sensitivity
        {"code": "ATR-A", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.1_ATRBuffer", "desc": "vol_buffer_atr=0.00 (fixed 3pt)", "overrides": {"volatility_buffer_atr_mult": 0.0}, "ref_code": "S4-BASE"},
        {"code": "ATR-B", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.1_ATRBuffer", "desc": "vol_buffer_atr=0.05", "overrides": {"volatility_buffer_atr_mult": 0.05}, "ref_code": "ATR-A"},
        {"code": "ATR-C", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.1_ATRBuffer", "desc": "vol_buffer_atr=0.08", "overrides": {"volatility_buffer_atr_mult": 0.08}, "ref_code": "ATR-A"},
        {"code": "ATR-D", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.1_ATRBuffer", "desc": "vol_buffer_atr=0.12 (baseline)", "overrides": {"volatility_buffer_atr_mult": 0.12}, "ref_code": "ATR-A"},
        {"code": "ATR-E", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.1_ATRBuffer", "desc": "vol_buffer_atr=0.16", "overrides": {"volatility_buffer_atr_mult": 0.16}, "ref_code": "ATR-A"},
        {"code": "ATR-F", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.1_ATRBuffer", "desc": "vol_buffer_atr=0.20", "overrides": {"volatility_buffer_atr_mult": 0.20}, "ref_code": "ATR-A"},

        # Test 4.2 Next-Open Acceptance & Gap Filter
        {"code": "CF-OPEN-OFF", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.2_NextOpenGap", "desc": "Disable next-open & gap checks", "overrides": {"require_next_open_outside_or": False, "max_entry_gap_atr_mult": 0.0}, "ref_code": "S4-BASE"},
        {"code": "GAP-A", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.2_NextOpenGap", "desc": "Next-open outside OR, no gap cap", "overrides": {"require_next_open_outside_or": True, "max_entry_gap_atr_mult": 0.0}, "ref_code": "CF-OPEN-OFF"},
        {"code": "GAP-B", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.2_NextOpenGap", "desc": "max_entry_gap_atr_mult=0.50", "overrides": {"max_entry_gap_atr_mult": 0.50}, "ref_code": "GAP-A"},
        {"code": "GAP-C", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.2_NextOpenGap", "desc": "max_entry_gap_atr_mult=0.75 (baseline)", "overrides": {"max_entry_gap_atr_mult": 0.75}, "ref_code": "GAP-A"},
        {"code": "GAP-D", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.2_NextOpenGap", "desc": "max_entry_gap_atr_mult=1.00", "overrides": {"max_entry_gap_atr_mult": 1.00}, "ref_code": "GAP-A"},
        {"code": "GAP-E", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.2_NextOpenGap", "desc": "max_entry_gap_atr_mult=1.25", "overrides": {"max_entry_gap_atr_mult": 1.25}, "ref_code": "GAP-A"},
        {"code": "CF-OPEN-UNBUF", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.2_NextOpenGap", "desc": "Unbuffered next-open outside OR", "overrides": {"next_open_check_with_buffer": False}, "ref_code": "S4-BASE"},

        # Test 4.3 Previous-Candle Confirmation
        {"code": "PREV-A", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.3_PrevExtreme", "desc": "Disable prev LTF break", "overrides": {"require_prev_ltf_extreme_break": False}, "ref_code": "S4-BASE"},
        {"code": "PREV-B", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.3_PrevExtreme", "desc": "Prev LTF high/low (baseline)", "overrides": {"require_prev_ltf_extreme_break": True, "prev_ltf_break_reference": "high_low"}, "ref_code": "PREV-A"},
        {"code": "PREV-C", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.3_PrevExtreme", "desc": "Prev LTF close", "overrides": {"require_prev_ltf_extreme_break": True, "prev_ltf_break_reference": "close"}, "ref_code": "PREV-A"},
        {"code": "PREV-D", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.3_PrevExtreme", "desc": "Prev LTF high/low + 0.05 ATR", "overrides": {"require_prev_ltf_extreme_break": True, "prev_ltf_break_reference": "high_low", "prev_ltf_break_atr_mult": 0.05}, "ref_code": "PREV-B"},

        # Test 4.4 Confirmation Candle Strength
        {"code": "BODY-A", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.4_CandleQuality", "desc": "body_to_range=0.00 (baseline)", "overrides": {"min_body_to_range_ratio": 0.0}, "ref_code": "S4-BASE"},
        {"code": "BODY-B", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.4_CandleQuality", "desc": "body_to_range=0.20", "overrides": {"min_body_to_range_ratio": 0.20}, "ref_code": "S4-BASE"},
        {"code": "BODY-C", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.4_CandleQuality", "desc": "body_to_range=0.25", "overrides": {"min_body_to_range_ratio": 0.25}, "ref_code": "S4-BASE"},
        {"code": "BODY-D", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.4_CandleQuality", "desc": "body_to_range=0.30", "overrides": {"min_body_to_range_ratio": 0.30}, "ref_code": "S4-BASE"},
        {"code": "CF-CP-55", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.4_CandleQuality", "desc": "close_position=0.55", "overrides": {"min_close_position_pct": 0.55}, "ref_code": "S4-BASE"},
        {"code": "CF-CP-65", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.4_CandleQuality", "desc": "close_position=0.65", "overrides": {"min_close_position_pct": 0.65}, "ref_code": "S4-BASE"},
        {"code": "CF-CP-75", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.4_CandleQuality", "desc": "close_position=0.75", "overrides": {"min_close_position_pct": 0.75}, "ref_code": "S4-BASE"},

        # Test 4.5 Post-Entry Continuation State Machine
        {"code": "CF-FTF-MFE-2B-15", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.5_Continuation", "desc": "mfe_only: 2b, 0.15R", "overrides": {"continuation_mode": "mfe_only", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.15}, "ref_code": "S4-BASE"},
        {"code": "CF-FTF-MFE-2B-20", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.5_Continuation", "desc": "mfe_only: 2b, 0.20R", "overrides": {"continuation_mode": "mfe_only", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.20}, "ref_code": "S4-BASE"},
        {"code": "CF-FTF-MFE-2B-25", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.5_Continuation", "desc": "mfe_only: 2b, 0.25R", "overrides": {"continuation_mode": "mfe_only", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.25}, "ref_code": "S4-BASE"},
        {"code": "CF-FTF-HOLD-2B-15", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.5_Continuation", "desc": "hold_protects_consolidation: 2b, 0.15R", "overrides": {"continuation_mode": "hold_protects_consolidation", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.15}, "ref_code": "S4-BASE"},
        {"code": "CF-FTF-HOLD-2B-20", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.5_Continuation", "desc": "hold_protects_consolidation: 2b, 0.20R", "overrides": {"continuation_mode": "hold_protects_consolidation", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.20}, "ref_code": "S4-BASE"},
        {"code": "CF-FTF-HOLD-2B-25", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.5_Continuation", "desc": "hold_protects_consolidation: 2b, 0.25R", "overrides": {"continuation_mode": "hold_protects_consolidation", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.25}, "ref_code": "S4-BASE"},
        {"code": "CF-FTF-HOLD-3B-25", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.5_Continuation", "desc": "hold_protects_consolidation: 3b, 0.25R", "overrides": {"continuation_mode": "hold_protects_consolidation", "continuation_window_bars": 3, "continuation_min_mfe_r": 0.25}, "ref_code": "S4-BASE"},
        {"code": "CF-FTF-BOTH-2B-20", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.5_Continuation", "desc": "require_both_mfe_and_hold: 2b, 0.20R", "overrides": {"continuation_mode": "require_both_mfe_and_hold", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.20}, "ref_code": "S4-BASE"},
        {"code": "CF-FTF-EXT-2B-20", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.5_Continuation", "desc": "require_mfe_and_new_extreme: 2b, 0.20R", "overrides": {"continuation_mode": "require_mfe_and_new_extreme", "continuation_window_bars": 2, "continuation_min_mfe_r": 0.20}, "ref_code": "S4-BASE"},

        # Test 4.6 Time Cutoff & Fill-Extension
        {"code": "CF-TIME-1100", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.6_Cutoff", "desc": "permitted_entry_end=11:00", "overrides": {"permitted_entry_end": "11:00"}, "ref_code": "S4-BASE"},
        {"code": "CF-EXT-FILL", "family": "code_fixes", "strat_key": "code_fixes", "tier": "experimental", "group": "4.6_Cutoff", "desc": "enforce_fill_extension_limit=True", "overrides": {"enforce_fill_extension_limit": True}, "ref_code": "S4-BASE"},

        # =====================================================================
        # STRATEGY 5: OrbVersion2Strategy_v2_3
        # =====================================================================
        {"code": "V23-A", "family": "v2_3", "strat_key": "v2_3", "tier": "baseline", "group": "5.1_Ablation", "desc": "v2.3 full baseline", "overrides": {}, "ref_code": "CTRL-V22"},
        {"code": "S5-LEGACY-ATR", "family": "v2_3", "strat_key": "v2_3", "tier": "diagnostic", "group": "5.0_Causality", "desc": "Legacy open-bar ATR audit", "overrides": {"atr_causality_mode": "legacy_open_bar"}, "ref_code": "V23-A"},

        # Test 5.1 Leave-One-Out Ablation Matrix (note: ref_code="V23-X" vs "V23-A" measures what the feature removed!)
        {"code": "V23-B", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.1_Ablation", "desc": "Disable volatility buffer", "overrides": {"volatility_buffer_atr_mult": 0.0}, "ref_code": "V23-A"},
        {"code": "V23-C", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.1_Ablation", "desc": "Disable body & close-pos filter", "overrides": {"min_body_to_range_ratio": 0.0, "min_close_position_pct": 0.0}, "ref_code": "V23-A"},
        {"code": "V23-D", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.1_Ablation", "desc": "Disable entry-time restrictions", "overrides": {"blocked_entry_windows": [], "permitted_entry_end": "11:30"}, "ref_code": "V23-A"},
        {"code": "V23-E", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.1_Ablation", "desc": "Disable OR width bounds", "overrides": {"min_or_width_points": 0.0, "max_or_width_points": 0.0}, "ref_code": "V23-A"},
        {"code": "V23-F", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.1_Ablation", "desc": "Disable next-open & gap checks", "overrides": {"require_next_open_outside_or": False, "max_entry_gap_atr_mult": 0.0}, "ref_code": "V23-A"},
        {"code": "V23-G", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.1_Ablation", "desc": "Disable profit protection", "overrides": {"enable_profit_protection": False}, "ref_code": "V23-A"},
        {"code": "V23-H", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.1_Ablation", "desc": "Disable prev LTF extreme", "overrides": {"require_prev_ltf_extreme_break": False}, "ref_code": "V23-A"},
        {"code": "V23-I", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.1_Ablation", "desc": "Disable max extension filter", "overrides": {"max_entry_extension_points": 9999.0, "max_entry_extension_atr_mult": 99.0}, "ref_code": "V23-A"},

        # Test 5.2 Version A vs Version B Acceptance
        {"code": "V23-VB-UNBUF", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.2_Acceptance", "desc": "Version B 2-bar hold (unbuffered)", "overrides": {"acceptance_mode": "version_b", "hold_candle_require_buffer": False}, "ref_code": "V23-A"},
        {"code": "V23-VB-BUF", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.2_Acceptance", "desc": "Version B 2-bar hold (buffered)", "overrides": {"acceptance_mode": "version_b", "hold_candle_require_buffer": True}, "ref_code": "V23-A"},

        # Test 5.3 Stop-Loss Model Comparison
        {"code": "V23-SL-OPP", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.3_StopLoss", "desc": "or_opposite", "overrides": {"stop_loss_mode": "or_opposite"}, "ref_code": "V23-A"},
        {"code": "V23-SL-MID", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.3_StopLoss", "desc": "or_midpoint (baseline)", "overrides": {"stop_loss_mode": "or_midpoint"}, "ref_code": "V23-A"},
        {"code": "V23-SL-HTF", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.3_StopLoss", "desc": "htf_setup_candle_low_high", "overrides": {"stop_loss_mode": "htf_setup_candle_low_high"}, "ref_code": "V23-A"},
        {"code": "V23-SL-ATR", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.3_StopLoss", "desc": "atr 1.2x", "overrides": {"stop_loss_mode": "atr", "atr_stop_mult": 1.2}, "ref_code": "V23-A"},
        {"code": "V23-SL-HYB", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.3_StopLoss", "desc": "hybrid [0.8, 1.8] ATR", "overrides": {"stop_loss_mode": "hybrid", "hybrid_min_atr_mult": 0.8, "hybrid_max_atr_mult": 1.8}, "ref_code": "V23-A"},

        # Test 5.4 Profit Protection & Profit-Lock Floor Sensitivity
        {"code": "PRO-A", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.4_Protection", "desc": "No protection", "overrides": {"enable_profit_protection": False}, "ref_code": "V23-A"},
        {"code": "PRO-B", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.4_Protection", "desc": "0.4R->-0.45R + BE @ 0.75R only", "overrides": {"enable_protect_stage_swing_trail": False, "enable_protect_stage_profit_lock": False}, "ref_code": "PRO-A"},
        {"code": "PRO-C", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.4_Protection", "desc": "0.4R->-0.35R, BE@0.75R, Swing@0.90R", "overrides": {"profit_protect_stop_r": -0.35, "profit_protect_breakeven_r": 0.75, "swing_trail_activation_r": 0.90}, "ref_code": "PRO-A"},
        {"code": "PRO-D", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.4_Protection", "desc": "0.5R->-0.25R, BE@0.85R, Swing@1.00R", "overrides": {"profit_protect_activation_r": 0.50, "profit_protect_stop_r": -0.25, "profit_protect_breakeven_r": 0.85, "swing_trail_activation_r": 1.00}, "ref_code": "PRO-A"},
        {"code": "LOCK-OFF", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.4_ProfitFloor", "desc": "Disable 1.0R profit-lock floor", "overrides": {"enable_protect_stage_profit_lock": False}, "ref_code": "PRO-A"},
        {"code": "LOCK-25", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.4_ProfitFloor", "desc": "1.0R lock floor = +0.25R", "overrides": {"profit_lock_1r_floor": 0.25}, "ref_code": "PRO-A"},
        {"code": "LOCK-50", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.4_ProfitFloor", "desc": "1.0R lock floor = +0.50R (baseline)", "overrides": {"profit_lock_1r_floor": 0.50}, "ref_code": "PRO-A"},
        {"code": "LOCK-75", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.4_ProfitFloor", "desc": "1.0R lock floor = +0.75R", "overrides": {"profit_lock_1r_floor": 0.75}, "ref_code": "PRO-A"},

        # Test 5.5 Separate Retest-and-Reclaim
        {"code": "V23-RR-5", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.5_RetestReclaim", "desc": "retest_and_reclaim (5pt zone)", "overrides": {"entry_mode": "retest_and_reclaim", "retest_tolerance_points": 5.0}, "ref_code": "V23-A"},
        {"code": "V23-RR-10", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.5_RetestReclaim", "desc": "retest_and_reclaim (10pt zone)", "overrides": {"entry_mode": "retest_and_reclaim", "retest_tolerance_points": 10.0}, "ref_code": "V23-A"},
        {"code": "V23-RR-OPEN", "family": "v2_3", "strat_key": "v2_3", "tier": "experimental", "group": "5.5_RetestReclaim", "desc": "retest_and_reclaim (8pt, continuous morning)", "overrides": {"entry_mode": "retest_and_reclaim", "retest_tolerance_points": 8.0, "blocked_entry_windows": [], "permitted_entry_end": "11:30"}, "ref_code": "V23-D"},
    ]
    return exps


def execute_single_spec(
    exp: dict[str, Any],
    ltf_candles: list[dict[str, Any]],
    htf_candles: list[dict[str, Any]],
    config: BacktestConfig,
) -> tuple[BacktestRunOut, Any, dict[str, Any], dict[str, Any]]:
    spec = STRATEGY_SPECS[exp["strat_key"]]
    merged_params = {**spec["base_params"], **exp.get("overrides", {})}
    strat_instance = spec["cls"](parameters=merged_params)
    run = run_backtest_simulation(
        strategy=strat_instance,
        strategy_id=spec["id"],
        strategy_name=f"{spec['name']} [{exp['code']}]",
        strategy_version=1,
        instrument_key=INSTRUMENT_KEY,
        symbol=SYMBOL,
        timeframe="15m",
        start_date=START_DATE,
        end_date=END_DATE,
        candles=ltf_candles,
        setup_candles=htf_candles,
        config=config,
    )
    summary = summarize_orb_run(run, label=exp["code"], tier=exp["tier"])
    executed_dates = {t.session_date for t in run.trades}
    cf = evaluate_run_counterfactuals(
        strat_instance,
        candles=ltf_candles,
        config=config,
        executed_session_dates=executed_dates,
        executed_trades=run.trades,
    )
    mfe_040 = analyze_mfe_040r_reversals(run)
    return run, strat_instance, summary, {"counterfactuals": cf, "mfe_040r_report": mfe_040}


def run_gate0_and_s1_audits(
    ltf_candles: list[dict[str, Any]],
    htf_candles: list[dict[str, Any]],
    config: BacktestConfig,
    results_by_code: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Run Gate 0 completed-HTF EMA bucket alignment audit, S1 filter overlap decomposition,
    and promoted WF1 Strategy Lab preset 1:1 parity checks without perturbing the 174-run index.
    """
    # 1. Gate 0: S3 completed_htf_ema alignment (exchange_clock 09:15 vs orb_anchored 09:30 + setup_candles=None parity)
    gate0: dict[str, Any] = {}
    for mode in ("exchange_clock", "orb_anchored"):
        strat_with_setup = OrbVersion2Strategy_DirectionalTiming_WF1(
            parameters={"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5, "htf_ema_alignment": mode}
        )
        run_with_setup = run_backtest_simulation(
            strategy=strat_with_setup,
            strategy_id="strat_orb_v2_timing_wf1",
            strategy_name=f"Gate0 S3 ({mode}, setup_candles=htf_30m)",
            strategy_version=1,
            instrument_key=INSTRUMENT_KEY,
            symbol=SYMBOL,
            timeframe="15m",
            start_date=START_DATE,
            end_date=END_DATE,
            candles=ltf_candles,
            setup_candles=htf_candles,
            config=config,
        )
        strat_synth = OrbVersion2Strategy_DirectionalTiming_WF1(
            parameters={"setup_timeframe": "30m", "entry_timeframe": "15m", "risk_reward_ratio": 1.5, "htf_ema_alignment": mode}
        )
        run_synth = run_backtest_simulation(
            strategy=strat_synth,
            strategy_id="strat_orb_v2_timing_wf1",
            strategy_name=f"Gate0 S3 ({mode}, setup_candles=None)",
            strategy_version=1,
            instrument_key=INSTRUMENT_KEY,
            symbol=SYMBOL,
            timeframe="15m",
            start_date=START_DATE,
            end_date=END_DATE,
            candles=ltf_candles,
            setup_candles=None,
            config=config,
        )
        sig_a = [(t.session_date, t.entry_time, t.direction, t.net_pnl) for t in run_with_setup.trades]
        sig_b = [(t.session_date, t.entry_time, t.direction, t.net_pnl) for t in run_synth.trades]
        assert sig_a == sig_b, f"Gate 0 setup_candles vs None parity failed for {mode}!"
        # Verify strictly causal completed HTF bar timestamp on every executed trade
        causal_violations = 0
        for t in run_with_setup.trades:
            diag = t.diagnostics or {}
            ema_close_ts = diag.get("htf_ema_completed_bar_close_time")
            # Confirmation bar closed strictly before or at entry_time (entry is on next bar open)
            if ema_close_ts is not None and int(ema_close_ts) > int(t.entry_time):
                causal_violations += 1
        assert causal_violations == 0, f"Gate 0 causal violation in {mode}: {causal_violations}"
        s_mode = summarize_orb_run(run_with_setup, label=f"S3-{mode}", tier="audit")
        gate0[mode] = {
            "setup_candles_vs_none_identical": True,
            "causal_lookahead_violations": causal_violations,
            "trades": s_mode["trades"],
            "net_pnl": s_mode["net_pnl"],
            "win_rate_pct": s_mode["win_rate_pct"],
            "profit_factor": s_mode["profit_factor"],
            "expectancy_r": s_mode["expectancy_r"],
            "max_drawdown_pct": s_mode["max_drawdown_pct"],
            "fb_plus_nft_rate_pct": s_mode["fb_plus_nft_rate_pct"],
            "walk_forward": s_mode["walk_forward"],
        }

    # 2. S1 Filter Overlap Decomposition (S1-BASE vs BUF-C standalone vs FB-G standalone vs S1-CANDIDATE FB-G+BUF-C)
    def _trade_keys(code: str) -> set[tuple[str, int, str]]:
        return {(str(t.session_date), int(t.entry_time), t.direction) for t in results_by_code[code]["run"].trades}

    k_base = _trade_keys("S1-BASE")
    k_bufc = _trade_keys("BUF-C")
    k_fbg = _trade_keys("FB-G")
    k_s1c = _trade_keys("S1-CANDIDATE")
    removed_by_bufc = sorted(k_base - k_bufc)
    removed_by_fbg = sorted(k_base - k_fbg)
    removed_by_s1c = sorted(k_base - k_s1c)
    s1_decomp = {
        "s1_base_trades": len(k_base),
        "buf_c_standalone_trades": len(k_bufc),
        "fb_g_standalone_trades": len(k_fbg),
        "s1_candidate_fb_g_plus_buf_c_trades": len(k_s1c),
        "removed_by_buf_c_vs_base_count": len(removed_by_bufc),
        "removed_by_fb_g_vs_base_count": len(removed_by_fbg),
        "removed_by_s1_candidate_vs_base_count": len(removed_by_s1c),
        "buf_c_removals_subset_of_fb_g_on_nifty": set(removed_by_bufc).issubset(set(removed_by_fbg)),
        "fb_g_and_s1_candidate_identical_on_nifty": k_fbg == k_s1c,
        "explanation": (
            "On NIFTY 50 (15m ATR ~30-40 pts), max(3.0, 0.08*ATR) marginally exceeds 3.0 pts only when ATR > 37.5 pts; "
            "both marginal setups rejected by BUF-C already had confirmation body_ratio < 0.35 and were rejected by FB-G. "
            "BUF-C (0.08*ATR) remains active on higher-priced/higher-ATR instruments such as BANKNIFTY (ATR ~90-130 pts -> 7.2-10.4 pt buffer)."
        ),
    }

    # 3. Verify promoted WF1 Strategy Lab presets match S3-CANDIDATE, S5-CANDIDATE, and S1-CANDIDATE 1:1
    preset_checks = [
        ("S3-CANDIDATE", OrbVersion2Strategy_DirectionalTiming_WF1, "strat_orb_v2_timing_wf1"),
        ("S5-CANDIDATE", OrbVersion2Strategy_v2_3_Pruned_WF1, "strat_orb_v2_3_pruned_wf1"),
        ("S1-CANDIDATE", OrbVersion2Strategy_FailedBreakouts_WF1, "strat_orb_v2_failed_wf1"),
    ]
    preset_parity: dict[str, Any] = {}
    for cand_code, cls_obj, sid in preset_checks:
        inst = cls_obj()
        prun = run_backtest_simulation(
            strategy=inst,
            strategy_id=sid,
            strategy_name=sid,
            strategy_version=1,
            instrument_key=INSTRUMENT_KEY,
            symbol=SYMBOL,
            timeframe="15m",
            start_date=START_DATE,
            end_date=END_DATE,
            candles=ltf_candles,
            setup_candles=htf_candles,
            config=config,
        )
        c_trades = [(t.session_date, t.entry_time, t.exit_time, t.net_pnl) for t in results_by_code[cand_code]["run"].trades]
        p_trades = [(t.session_date, t.entry_time, t.exit_time, t.net_pnl) for t in prun.trades]
        assert c_trades == p_trades, f"Preset parity mismatch for {sid} vs {cand_code}!"
        preset_parity[sid] = {
            "matches_candidate_code": cand_code,
            "trades": len(p_trades),
            "net_pnl": prun.metrics.net_pnl,
            "exact_trade_by_trade_match": True,
        }

    return {
        "gate0_htf_ema_alignment": gate0,
        "s1_filter_decomposition": s1_decomp,
        "promoted_wf1_preset_parity": preset_parity,
    }


def select_walk_forward_candidates(
    results_by_code: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Construct Walk-Forward Validated Combined Candidates for each of the 5 strategies.

    STRICT ANTI-OVERFITTING RULE:
    Candidate parameter selection inspects ONLY:
    - `discovery_2022_2023` (in-sample discovery)
    - `val1_2024` and `val2_2025` (chronological validation)
    - Counterfactual winner/loser preservation (`removed_target_1_5r_hits` vs `removed_losers_avoided`)
    `holdout_2026` is NEVER read or referenced by this function!
    """
    def _wf_score(code: str) -> tuple[float, float, float, int]:
        s = results_by_code[code]["summary"]
        wf = s["walk_forward"]
        disc_r = wf["discovery_2022_2023"]["expectancy_r"]
        v24_r = wf["val1_2024"]["expectancy_r"]
        v25_r = wf["val2_2025"]["expectancy_r"]
        min_val_r = min(v24_r, v25_r)
        mean_val_r = 0.5 * (v24_r + v25_r)
        trades_22_25 = (
            wf["discovery_2022_2023"]["trades"]
            + wf["val1_2024"]["trades"]
            + wf["val2_2025"]["trades"]
        )
        return (mean_val_r, min_val_r, disc_r, trades_22_25)

    def _improves_22_25(cand_code: str, base_code: str, min_trades_22_25: int = 40) -> bool:
        cm, cmin, cd, ct = _wf_score(cand_code)
        bm, bmin, bd, _ = _wf_score(base_code)
        if ct < min_trades_22_25:
            return False
        # Require positive validation mean & higher validation expectancy without collapsing discovery
        return cm > bm + 0.015 and cmin >= bmin - 0.03 and cd >= bd - 0.04

    def _shared_targets_sacrificed_22_25(cand_code: str, base_code: str) -> int:
        """Count shared-entry 1.5R TARGET hits sacrificed in 2022-2025 (never reads 2026!)."""
        base_trades = {
            (t.session_date, t.entry_time, t.direction): t
            for t in results_by_code[base_code]["run"].trades
            if t.session_date.year <= 2025
        }
        cand_trades = {
            (t.session_date, t.entry_time, t.direction): t
            for t in results_by_code[cand_code]["run"].trades
            if t.session_date.year <= 2025
        }
        sacrificed = 0
        for key, bt in base_trades.items():
            ct = cand_trades.get(key)
            if ct is not None and bt.exit_reason == "TARGET" and ct.exit_reason != "TARGET":
                sacrificed += 1
        return sacrificed

    candidates: list[dict[str, Any]] = []

    # 1. FailedBreakouts Combined Candidate
    s1_overrides: dict[str, Any] = {}
    s1_notes: list[str] = []
    # Check confirm delay (FB-A..FB-C; default is FB-A max_confirm_bars=1) on 2022-2025
    best_fb_delay = max(["FB-A", "FB-B", "FB-C"], key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 55 else -99.0)
    if best_fb_delay != "FB-A" and _improves_22_25(best_fb_delay, "S1-BASE", 55):
        s1_overrides.update(results_by_code[best_fb_delay]["exp"]["overrides"])
        s1_notes.append(best_fb_delay)
    # Single unified candle-quality pool (avoid collinear stacking of body_ratio + close_pos!)
    best_fb_candle = max(
        ["FB-D", "FB-E", "FB-F", "FB-G", "CP-A", "CP-B", "CP-C"],
        key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 55 else -99.0,
    )
    if best_fb_candle != "FB-F" and _improves_22_25(best_fb_candle, "S1-BASE", 55):
        s1_overrides.update(results_by_code[best_fb_candle]["exp"]["overrides"])
        s1_notes.append(best_fb_candle)
    # Check buffer (BUF-A..BUF-F; default is BUF-B 3pt fixed, 0.00 ATR)
    best_fb_buf = max(["BUF-A", "BUF-B", "BUF-C", "BUF-D", "BUF-E", "BUF-F"], key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 55 else -99.0)
    if best_fb_buf != "BUF-B" and _improves_22_25(best_fb_buf, "S1-BASE", 55):
        s1_overrides.update(results_by_code[best_fb_buf]["exp"]["overrides"])
        s1_notes.append(best_fb_buf)
    # Check post-entry continuation (FTF-1..FTF-3, FTF-B..FTF-D; guard 1.5R targets!)
    ftf_pool_s1 = [
        c for c in ("FTF-1", "FTF-2", "FTF-3", "FTF-B", "FTF-C", "FTF-D")
        if _shared_targets_sacrificed_22_25(c, "S1-BASE") <= 1
    ]
    if ftf_pool_s1:
        best_fb_ftf = max(ftf_pool_s1, key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 55 else -99.0)
        if _improves_22_25(best_fb_ftf, "S1-BASE", 55):
            s1_overrides.update(results_by_code[best_fb_ftf]["exp"]["overrides"])
            s1_notes.append(best_fb_ftf)
    candidates.append({
        "code": "S1-CANDIDATE",
        "family": "failed_breakouts",
        "strat_key": "failed_breakouts",
        "tier": "combined_candidate",
        "group": "6.0_CombinedCandidate",
        "desc": f"FailedBreakouts WF Candidate ({'+'.join(s1_notes) if s1_notes else 'Retain S1-BASE'})",
        "overrides": s1_overrides,
        "ref_code": "S1-BASE",
    })

    # 2. ChartReveals Combined Candidate
    s2_overrides: dict[str, Any] = {}
    s2_notes: list[str] = []
    best_cr_sl = max(["SL-A", "SL-B", "SL-C", "SL-D", "SL-E"], key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 60 else -99.0)
    if best_cr_sl != "SL-A" and _improves_22_25(best_cr_sl, "S2-BASE", 60):
        s2_overrides.update(results_by_code[best_cr_sl]["exp"]["overrides"])
        s2_notes.append(best_cr_sl)
    best_cr_pp = max(
        ["PP-A", "PP-B", "PP-C", "PP-D", "PP-E", "WD-NONE", "WD-RC-ONLY", "WD-BE-ONLY", "WD-SWING-ONLY", "WD-LOCK-OFF"],
        key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 60 else -99.0,
    )
    if best_cr_pp != "PP-D" and _improves_22_25(best_cr_pp, "S2-BASE", 60):
        s2_overrides.update(results_by_code[best_cr_pp]["exp"]["overrides"])
        s2_notes.append(best_cr_pp)
    if _improves_22_25("CR-OPEN-BUF", "S2-BASE", 60):
        s2_overrides.update(results_by_code["CR-OPEN-BUF"]["exp"]["overrides"])
        s2_notes.append("CR-OPEN-BUF")
    if _improves_22_25("CR-BODY-25", "S2-BASE", 60):
        s2_overrides.update(results_by_code["CR-BODY-25"]["exp"]["overrides"])
        s2_notes.append("CR-BODY-25")
    ftf_pool_s2 = [c for c in ("CR-FTF-C", "CR-FTF-2") if _shared_targets_sacrificed_22_25(c, "S2-BASE") <= 1]
    if ftf_pool_s2:
        best_cr_ftf = max(ftf_pool_s2, key=lambda c: _wf_score(c)[0])
        if _improves_22_25(best_cr_ftf, "S2-BASE", 60):
            s2_overrides.update(results_by_code[best_cr_ftf]["exp"]["overrides"])
            s2_notes.append(best_cr_ftf)
    candidates.append({
        "code": "S2-CANDIDATE",
        "family": "chart_reveals",
        "strat_key": "chart_reveals",
        "tier": "combined_candidate",
        "group": "6.0_CombinedCandidate",
        "desc": f"ChartReveals WF Candidate ({'+'.join(s2_notes) if s2_notes else 'Retain S2-BASE'})",
        "overrides": s2_overrides,
        "ref_code": "S2-BASE",
    })

    # 3. DirectionalTiming Combined Candidate
    s3_overrides: dict[str, Any] = {}
    s3_notes: list[str] = []
    # Prefer broad continuous rules over narrow stitched windows unless narrow windows dominate both 2024 & 2025
    best_dt_win = max(["DT-A", "DT-B", "DT-C", "DT-D", "DT-CUT-1100"], key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 55 else -99.0)
    if best_dt_win != "DT-D" and _improves_22_25(best_dt_win, "S3-BASE", 55):
        s3_overrides.update(results_by_code[best_dt_win]["exp"]["overrides"])
        s3_notes.append(best_dt_win)
    best_dt_or = max(["OR-A", "OR-B", "OR-C", "OR-D", "OR-E", "OR-F"], key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 55 else -99.0)
    if best_dt_or != "OR-C" and _improves_22_25(best_dt_or, "S3-BASE", 55):
        s3_overrides.update(results_by_code[best_dt_or]["exp"]["overrides"])
        s3_notes.append(best_dt_or)
    best_dt_ema = max(["EMA-A", "EMA-B", "EMA-C"], key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 45 else -99.0)
    if best_dt_ema != "EMA-A" and _improves_22_25(best_dt_ema, "S3-BASE", 45):
        s3_overrides.update(results_by_code[best_dt_ema]["exp"]["overrides"])
        s3_notes.append(best_dt_ema)
    if _improves_22_25("DT-OPEN-BUF", "S3-BASE", 50):
        s3_overrides.update(results_by_code["DT-OPEN-BUF"]["exp"]["overrides"])
        s3_notes.append("DT-OPEN-BUF")
    if _shared_targets_sacrificed_22_25("DT-FTF-2", "S3-BASE") <= 1 and _improves_22_25("DT-FTF-2", "S3-BASE", 50):
        s3_overrides.update(results_by_code["DT-FTF-2"]["exp"]["overrides"])
        s3_notes.append("DT-FTF-2")
    candidates.append({
        "code": "S3-CANDIDATE",
        "family": "directional_timing",
        "strat_key": "directional_timing",
        "tier": "combined_candidate",
        "group": "6.0_CombinedCandidate",
        "desc": f"DirectionalTiming WF Candidate ({'+'.join(s3_notes) if s3_notes else 'Retain S3-BASE'})",
        "overrides": s3_overrides,
        "ref_code": "S3-BASE",
    })

    # 4. CodeFixes Combined Candidate
    s4_overrides: dict[str, Any] = {}
    s4_notes: list[str] = []
    best_cf_atr = max(["ATR-A", "ATR-B", "ATR-C", "ATR-D", "ATR-E", "ATR-F"], key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 60 else -99.0)
    if best_cf_atr != "ATR-D" and _improves_22_25(best_cf_atr, "S4-BASE", 60):
        s4_overrides.update(results_by_code[best_cf_atr]["exp"]["overrides"])
        s4_notes.append(best_cf_atr)
    best_cf_gap = max(["GAP-A", "GAP-B", "GAP-C", "GAP-D", "GAP-E", "CF-OPEN-UNBUF"], key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 60 else -99.0)
    if best_cf_gap != "GAP-C" and _improves_22_25(best_cf_gap, "S4-BASE", 60):
        s4_overrides.update(results_by_code[best_cf_gap]["exp"]["overrides"])
        s4_notes.append(best_cf_gap)
    best_cf_prev = max(["PREV-A", "PREV-B", "PREV-C", "PREV-D"], key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 60 else -99.0)
    if best_cf_prev != "PREV-B" and _improves_22_25(best_cf_prev, "S4-BASE", 60):
        s4_overrides.update(results_by_code[best_cf_prev]["exp"]["overrides"])
        s4_notes.append(best_cf_prev)
    best_cf_body = max(["BODY-A", "BODY-B", "BODY-C", "BODY-D", "CF-CP-55", "CF-CP-65"], key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 55 else -99.0)
    if best_cf_body != "BODY-A" and _improves_22_25(best_cf_body, "S4-BASE", 55):
        s4_overrides.update(results_by_code[best_cf_body]["exp"]["overrides"])
        s4_notes.append(best_cf_body)
    ftf_pool_s4 = [
        c for c in ("CF-FTF-MFE-2B-15", "CF-FTF-MFE-2B-20", "CF-FTF-HOLD-2B-15", "CF-FTF-HOLD-2B-20", "CF-FTF-HOLD-2B-25")
        if _shared_targets_sacrificed_22_25(c, "S4-BASE") <= 1
    ]
    if ftf_pool_s4:
        best_cf_ftf = max(ftf_pool_s4, key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 60 else -99.0)
        if _improves_22_25(best_cf_ftf, "S4-BASE", 60):
            s4_overrides.update(results_by_code[best_cf_ftf]["exp"]["overrides"])
            s4_notes.append(best_cf_ftf)
    if _improves_22_25("CF-TIME-1100", "S4-BASE", 60):
        s4_overrides.update(results_by_code["CF-TIME-1100"]["exp"]["overrides"])
        s4_notes.append("CF-TIME-1100")
    candidates.append({
        "code": "S4-CANDIDATE",
        "family": "code_fixes",
        "strat_key": "code_fixes",
        "tier": "combined_candidate",
        "group": "6.0_CombinedCandidate",
        "desc": f"CodeFixes WF Candidate ({'+'.join(s4_notes) if s4_notes else 'Retain S4-BASE'})",
        "overrides": s4_overrides,
        "ref_code": "S4-BASE",
    })

    # 5. v2.3 Pruned / Validated Combined Candidate (drop any feature whose removal V23-B..I improved 2022-2025!)
    s5_overrides: dict[str, Any] = {}
    s5_notes: list[str] = []
    pruned_pp = False
    for abl_code in ("V23-B", "V23-C", "V23-D", "V23-E", "V23-F", "V23-G", "V23-H", "V23-I"):
        if _improves_22_25(abl_code, "V23-A", 45):
            s5_overrides.update(results_by_code[abl_code]["exp"]["overrides"])
            s5_notes.append(f"Prune({abl_code})")
            if abl_code == "V23-G":
                pruned_pp = True
    # Default stop in v2.3 is V23-SL-MID ("or_midpoint")
    best_v23_sl = max(["V23-SL-OPP", "V23-SL-MID", "V23-SL-HTF", "V23-SL-ATR", "V23-SL-HYB"], key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 45 else -99.0)
    if best_v23_sl != "V23-SL-MID" and _improves_22_25(best_v23_sl, "V23-A", 45):
        s5_overrides.update(results_by_code[best_v23_sl]["exp"]["overrides"])
        s5_notes.append(best_v23_sl)
    if not pruned_pp:
        best_v23_lock = max(["LOCK-OFF", "LOCK-25", "LOCK-50", "LOCK-75"], key=lambda c: _wf_score(c)[0] if _wf_score(c)[3] >= 45 else -99.0)
        if best_v23_lock != "LOCK-50" and _improves_22_25(best_v23_lock, "V23-A", 45):
            s5_overrides.update(results_by_code[best_v23_lock]["exp"]["overrides"])
            s5_notes.append(best_v23_lock)
    candidates.append({
        "code": "S5-CANDIDATE",
        "family": "v2_3",
        "strat_key": "v2_3",
        "tier": "combined_candidate",
        "group": "6.0_CombinedCandidate",
        "desc": f"ORB v2.3 WF Candidate ({'+'.join(s5_notes) if s5_notes else 'Retain V23-A'})",
        "overrides": s5_overrides,
        "ref_code": "V23-A",
    })

    return candidates


def export_research_outputs(
    out_dir: Path,
    hashes: dict[str, str],
    data_hashes: dict[str, str],
    ordered_codes: list[str],
    results_by_code: dict[str, dict[str, Any]],
    statutory_check: dict[str, dict[str, Any]],
    audits: dict[str, Any] | None = None,
) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. orb_ablation_matrix.csv
    matrix_path = out_dir / "orb_ablation_matrix.csv"
    matrix_fields = [
        "code", "family", "group", "tier", "description", "ref_code",
        "htf_setups", "ltf_confirmations", "trades", "net_pnl", "win_rate_pct", "profit_factor",
        "expectancy_inr", "expectancy_r", "max_drawdown_pct", "max_drawdown_inr", "max_consecutive_losses",
        "failed_breakout_exits", "failed_breakout_rate_pct",
        "no_follow_through_exits", "no_follow_through_rate_pct",
        "fb_plus_nft_exits", "fb_plus_nft_rate_pct", "fb_plus_nft_share_of_losing_pnl_pct",
        "mfe_under_025r_count", "mfe_under_025r_pct",
        "target_hits", "target_hit_rate_pct",
        "stop_loss_exits", "breakeven_exits", "trailing_stop_exits", "end_of_day_exits",
        "immediate_bar1_reversals", "gave_back_mfe_over_040r",
        "avg_stop_distance_pts", "avg_quantity", "avg_planned_risk_inr", "avg_entry_extension_pts",
        "avg_mfe_r", "avg_mae_r",
        "disc_22_23_trades", "disc_22_23_net_pnl", "disc_22_23_exp_r",
        "val_2024_trades", "val_2024_net_pnl", "val_2024_exp_r",
        "val_2025_trades", "val_2025_net_pnl", "val_2025_exp_r",
        "holdout_2026_trades", "holdout_2026_net_pnl", "holdout_2026_exp_r",
        "oos_24_26_trades", "oos_24_26_net_pnl", "oos_24_26_exp_r",
        "pair_removed_entries", "pair_removed_winners", "pair_removed_losers_avoided",
        "pair_removed_target_1_5r", "pair_removed_1r_mfe", "pair_removed_cf_net_pnl",
        "pair_shared_modified_exits", "pair_shared_targets_sacrificed", "pair_shared_1r_cut_early",
        "pair_shared_net_pnl_delta",
        "cf_rejected_opportunities", "cf_winners_removed", "cf_losers_avoided",
        "cf_target_1_5r_removed", "cf_net_pnl_removed", "cf_net_value_saved_inr",
        "cf_portfolio_exec_opportunities", "cf_portfolio_winners_removed", "cf_portfolio_losers_avoided",
        "cf_portfolio_target_1_5r_removed", "cf_portfolio_net_pnl_removed", "cf_portfolio_net_value_saved_inr",
        "cf_portfolio_expectancy_r", "cf_conflict_executed_trade", "cf_conflict_earlier_rejected",
        "cf_conflict_open_position",
    ]
    with matrix_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=matrix_fields)
        writer.writeheader()
        for code in ordered_codes:
            item = results_by_code[code]
            exp = item["exp"]
            s = item["summary"]
            wf = s["walk_forward"]
            pair = item.get("ablation_pair") or {}
            cf = item["extra"]["counterfactuals"]
            pcf = cf.get("portfolio_constrained") or {}
            c_brk = pcf.get("conflict_breakdown") or {}
            writer.writerow({
                "code": code,
                "family": exp["family"],
                "group": exp["group"],
                "tier": exp["tier"],
                "description": exp["desc"],
                "ref_code": exp.get("ref_code") or "",
                "htf_setups": s["htf_setups"],
                "ltf_confirmations": s["ltf_confirmations"],
                "trades": s["trades"],
                "net_pnl": s["net_pnl"],
                "win_rate_pct": s["win_rate_pct"],
                "profit_factor": s["profit_factor"],
                "expectancy_inr": s["expectancy_inr"],
                "expectancy_r": s["expectancy_r"],
                "max_drawdown_pct": s["max_drawdown_pct"],
                "max_drawdown_inr": s["max_drawdown_inr"],
                "max_consecutive_losses": s["max_consecutive_losses"],
                "failed_breakout_exits": s["failed_breakout_exits"],
                "failed_breakout_rate_pct": s["failed_breakout_rate_pct"],
                "no_follow_through_exits": s["no_follow_through_exits"],
                "no_follow_through_rate_pct": s["no_follow_through_rate_pct"],
                "fb_plus_nft_exits": s["fb_plus_nft_exits"],
                "fb_plus_nft_rate_pct": s["fb_plus_nft_rate_pct"],
                "fb_plus_nft_share_of_losing_pnl_pct": s["fb_plus_nft_share_of_losing_pnl_pct"],
                "mfe_under_025r_count": s["mfe_under_025r_count"],
                "mfe_under_025r_pct": s["mfe_under_025r_pct"],
                "target_hits": s["target_hits"],
                "target_hit_rate_pct": s["target_hit_rate_pct"],
                "stop_loss_exits": s["stop_loss_exits"],
                "breakeven_exits": s["breakeven_exits"],
                "trailing_stop_exits": s["trailing_stop_exits"],
                "end_of_day_exits": s["end_of_day_exits"],
                "immediate_bar1_reversals": s["immediate_bar1_reversals"],
                "gave_back_mfe_over_040r": s["gave_back_mfe_over_040r"],
                "avg_stop_distance_pts": s["avg_stop_distance_pts"],
                "avg_quantity": s["avg_quantity"],
                "avg_planned_risk_inr": s["avg_planned_risk_inr"],
                "avg_entry_extension_pts": s["avg_entry_extension_pts"],
                "avg_mfe_r": s["avg_mfe_r"],
                "avg_mae_r": s["avg_mae_r"],
                "disc_22_23_trades": wf["discovery_2022_2023"]["trades"],
                "disc_22_23_net_pnl": wf["discovery_2022_2023"]["net_pnl"],
                "disc_22_23_exp_r": wf["discovery_2022_2023"]["expectancy_r"],
                "val_2024_trades": wf["val1_2024"]["trades"],
                "val_2024_net_pnl": wf["val1_2024"]["net_pnl"],
                "val_2024_exp_r": wf["val1_2024"]["expectancy_r"],
                "val_2025_trades": wf["val2_2025"]["trades"],
                "val_2025_net_pnl": wf["val2_2025"]["net_pnl"],
                "val_2025_exp_r": wf["val2_2025"]["expectancy_r"],
                "holdout_2026_trades": wf["holdout_2026"]["trades"],
                "holdout_2026_net_pnl": wf["holdout_2026"]["net_pnl"],
                "holdout_2026_exp_r": wf["holdout_2026"]["expectancy_r"],
                "oos_24_26_trades": wf["combined_oos_2024_2026"]["trades"],
                "oos_24_26_net_pnl": wf["combined_oos_2024_2026"]["net_pnl"],
                "oos_24_26_exp_r": wf["combined_oos_2024_2026"]["expectancy_r"],
                "pair_removed_entries": pair.get("removed_entries_count", 0),
                "pair_removed_winners": pair.get("removed_winners", 0),
                "pair_removed_losers_avoided": pair.get("removed_losers_avoided", 0),
                "pair_removed_target_1_5r": pair.get("removed_target_1_5r_hits", 0),
                "pair_removed_1r_mfe": pair.get("removed_1r_mfe_trades", 0),
                "pair_removed_cf_net_pnl": pair.get("removed_counterfactual_net_pnl", 0.0),
                "pair_shared_modified_exits": pair.get("modified_shared_exits_count", 0),
                "pair_shared_targets_sacrificed": pair.get("shared_target_1_5r_sacrificed", 0),
                "pair_shared_1r_cut_early": pair.get("shared_1r_mfe_cut_early", 0),
                "pair_shared_net_pnl_delta": pair.get("shared_net_pnl_delta", 0.0),
                "cf_rejected_opportunities": cf["total_rejected_opportunities"],
                "cf_winners_removed": cf["total_winners_removed"],
                "cf_losers_avoided": cf["total_losers_avoided"],
                "cf_target_1_5r_removed": cf["total_target_1_5r_removed"],
                "cf_net_pnl_removed": cf["total_counterfactual_net_pnl"],
                "cf_net_value_saved_inr": cf["total_net_value_saved_inr"],
                "cf_portfolio_exec_opportunities": pcf.get("executable_opportunities", 0),
                "cf_portfolio_winners_removed": pcf.get("winners_removed", 0),
                "cf_portfolio_losers_avoided": pcf.get("losers_avoided", 0),
                "cf_portfolio_target_1_5r_removed": pcf.get("target_1_5r_removed", 0),
                "cf_portfolio_net_pnl_removed": pcf.get("counterfactual_net_pnl", 0.0),
                "cf_portfolio_net_value_saved_inr": pcf.get("net_value_saved_inr", 0.0),
                "cf_portfolio_expectancy_r": pcf.get("expectancy_r", 0.0),
                "cf_conflict_executed_trade": c_brk.get("CONFLICTS_WITH_EXECUTED_TRADE", 0),
                "cf_conflict_earlier_rejected": c_brk.get("CONFLICTS_WITH_EARLIER_REJECTED_SETUP", 0),
                "cf_conflict_open_position": c_brk.get("POSITION_ALREADY_OPEN", 0),
            })

    # 2. orb_counterfactual_rejections.csv (for baselines + combined candidates)
    cf_path = out_dir / "orb_counterfactual_rejections.csv"
    key_codes_for_cf = [
        c for c in ordered_codes
        if results_by_code[c]["exp"]["tier"] in ("baseline", "combined_candidate")
    ]
    cf_fields = [
        "experiment_code", "family", "tier", "stage", "rejection_reason", "session_date",
        "direction", "confirmation_time_ist", "confirmation_close", "next_bar_open",
        "body_to_range_ratio", "close_position", "orb_high", "orb_low", "orb_width", "atr_value",
        "counterfactual_executable", "non_executable_reason",
        "portfolio_executable", "portfolio_conflict_reason",
        "counterfactual_fill", "counterfactual_stop_loss", "counterfactual_target", "counterfactual_qty",
        "counterfactual_exit_price", "counterfactual_exit_reason", "counterfactual_holding_bars",
        "counterfactual_net_pnl", "counterfactual_realized_r",
        "counterfactual_mfe_points", "counterfactual_mfe_r",
        "counterfactual_mae_points", "counterfactual_mae_r",
        "reached_1r_mfe", "reached_target_1_5r",
    ]
    with cf_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=cf_fields)
        writer.writeheader()
        for code in key_codes_for_cf:
            item = results_by_code[code]
            exp = item["exp"]
            for rec in item["extra"]["counterfactuals"]["records"]:
                row = {k: rec.get(k) for k in cf_fields if k not in ("experiment_code", "family", "tier")}
                row["experiment_code"] = code
                row["family"] = exp["family"]
                row["tier"] = exp["tier"]
                writer.writerow(row)

    # 3. orb_benchmark_trades_candidates.csv (controls + baselines + combined candidates)
    trades_path = out_dir / "orb_benchmark_trades_candidates.csv"
    benchmark_codes = [
        c for c in ordered_codes
        if results_by_code[c]["exp"]["tier"] in ("control", "baseline", "combined_candidate")
    ]
    trade_fields = [
        "experiment_code", "family", "tier", "trade_number", "session_date", "direction",
        "entry_time_ist", "exit_time_ist", "entry_price", "exit_price", "stop_loss", "target",
        "quantity", "planned_risk_points", "planned_risk_amount", "gross_pnl", "brokerage",
        "other_charges", "total_charges", "net_pnl", "realized_r", "mfe_points", "mfe_r",
        "mae_points", "mae_r", "holding_duration_bars", "exit_reason",
        "orb_high", "orb_low", "orb_width", "effective_breakout_buffer", "extension_points",
        "setup_to_entry_delay_bars", "confirmation_body_ratio", "confirmation_close_position",
        "entry_time_window_ist", "trade_failure_classification", "continuation_lifecycle_state",
        "mfe_r_bar1", "mfe_r_bar2", "mfe_r_bar3", "bars_held_outside_or",
        "htf_ema_alignment", "htf_ema_completed_bar_open_time", "htf_ema_completed_bar_close_time",
        "continuation_mode_applied", "continuation_exit_triggered", "eventual_target_sacrificed",
    ]
    with trades_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=trade_fields)
        writer.writeheader()
        for code in benchmark_codes:
            item = results_by_code[code]
            exp = item["exp"]
            run: BacktestRunOut = item["run"]
            for t in run.trades:
                diag = t.diagnostics or {}
                et_ist = datetime.fromtimestamp(t.entry_time, tz=timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M")
                xt_ist = datetime.fromtimestamp(t.exit_time, tz=timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M")
                writer.writerow({
                    "experiment_code": code,
                    "family": exp["family"],
                    "tier": exp["tier"],
                    "trade_number": t.trade_number,
                    "session_date": str(t.session_date),
                    "direction": t.direction,
                    "entry_time_ist": et_ist,
                    "exit_time_ist": xt_ist,
                    "entry_price": t.entry_price,
                    "exit_price": t.exit_price,
                    "stop_loss": t.stop_loss,
                    "target": t.target,
                    "quantity": t.quantity,
                    "planned_risk_points": t.planned_risk_points,
                    "planned_risk_amount": t.planned_risk_amount,
                    "gross_pnl": t.gross_pnl,
                    "brokerage": t.brokerage,
                    "other_charges": t.other_charges,
                    "total_charges": t.brokerage_and_costs,
                    "net_pnl": t.net_pnl,
                    "realized_r": t.realized_r,
                    "mfe_points": t.mfe_points,
                    "mfe_r": t.mfe_r,
                    "mae_points": t.mae_points,
                    "mae_r": t.mae_r,
                    "holding_duration_bars": t.holding_duration_bars,
                    "exit_reason": t.exit_reason,
                    "orb_high": diag.get("orb_high"),
                    "orb_low": diag.get("orb_low"),
                    "orb_width": diag.get("orb_width"),
                    "effective_breakout_buffer": diag.get("effective_breakout_buffer"),
                    "extension_points": diag.get("extension_points"),
                    "setup_to_entry_delay_bars": diag.get("setup_to_entry_delay_bars"),
                    "confirmation_body_ratio": diag.get("confirmation_body_ratio"),
                    "confirmation_close_position": diag.get("confirmation_close_position"),
                    "entry_time_window_ist": diag.get("entry_time_window_ist"),
                    "trade_failure_classification": diag.get("trade_failure_classification"),
                    "continuation_lifecycle_state": diag.get("continuation_lifecycle_state"),
                    "mfe_r_bar1": diag.get("mfe_r_bar1"),
                    "mfe_r_bar2": diag.get("mfe_r_bar2"),
                    "mfe_r_bar3": diag.get("mfe_r_bar3"),
                    "bars_held_outside_or": diag.get("bars_held_outside_or"),
                    "htf_ema_alignment": diag.get("htf_ema_alignment"),
                    "htf_ema_completed_bar_open_time": diag.get("htf_ema_completed_bar_open_time"),
                    "htf_ema_completed_bar_close_time": diag.get("htf_ema_completed_bar_close_time"),
                    "continuation_mode_applied": diag.get("continuation_mode_applied"),
                    "continuation_exit_triggered": diag.get("continuation_exit_triggered"),
                    "eventual_target_sacrificed": diag.get("eventual_target_sacrificed"),
                })

    # 4. orb_experiment_configurations.json
    json_payload = {
        "programme": "ORB Quantitative Research Programme — Failed Breakout & No-Follow-Through Reduction",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "backtester_engine_version": results_by_code[ordered_codes[0]]["run"].config_snapshot.get("backtester_version", "unknown"),
        "release_reconciliation_notes": {
            "total_experiments": len(ordered_codes),
            "baseline_and_ablation_experiments": 169,
            "walk_forward_combined_candidates": 5,
            "statutory_futures_comparison_runs": len(statutory_check),
            "superseded_runs_note": (
                "An earlier interim run produced 172 experiments before two continuation sensitivity checks were added; "
                "this canonical release freezes the exact 174-experiment matrix (169 baseline/ablation + 5 WF candidates) "
                "under BACKTESTER_VERSION = '2.4.0-orb-research' with archived stdout (`orb_174_run_stdout.txt`) and SHA-256 provenance."
            ),
            "counterfactual_populations_note": (
                "Population 1 (`ablation_pair_vs_ref`) = baseline executed trades removed by a candidate filter; "
                "Population 2 (`counterfactual_totals` unconstrained) = standalone hypothetical replays of all rejected setups; "
                "Population 3 (`counterfactual_totals.portfolio_constrained`) = non-conflicting rejected setups chronologically executable "
                "alongside executed trades under max_trades_per_day, single open position, and daily loss constraints."
            ),
        },
        "immutability_hashes": hashes,
        "data_hashes": data_hashes,
        "frozen_benchmark_environment": {
            "instrument_key": INSTRUMENT_KEY,
            "symbol": SYMBOL,
            "setup_timeframe": "30m",
            "entry_timeframe": "15m",
            "opening_range_ist": "09:15-09:30",
            "start_date": str(START_DATE),
            "end_date": str(END_DATE),
            "initial_capital_inr": 1_000_000.0,
            "target_rr": 1.5,
            "sizing": "1.0% cash risk (initial_capital base, lot_size=25)",
            "slippage_points_per_side": 1.0,
            "brokerage_per_order_inr": 20.0,
            "collision_policy": "conservative_stop_first",
            "max_trades_per_day": 1,
        },
        "audits": audits or {},
        "statutory_futures_cost_comparison": statutory_check,
        "experiments": {
            code: {
                "experiment": results_by_code[code]["exp"],
                "strategy_parameters": results_by_code[code]["run"].config_snapshot.get("strategy_parameters", {}),
                "summary": results_by_code[code]["summary"],
                "ablation_pair_vs_ref": results_by_code[code].get("ablation_pair"),
                "counterfactual_by_reason": results_by_code[code]["extra"]["counterfactuals"]["by_reason"],
                "counterfactual_totals": {
                    k: v
                    for k, v in results_by_code[code]["extra"]["counterfactuals"].items()
                    if k not in ("records", "by_reason")
                },
                "mfe_040r_reversal_report": results_by_code[code]["extra"]["mfe_040r_report"],
                "rejection_breakdown": results_by_code[code]["run"].rejection_breakdown,
            }
            for code in ordered_codes
        },
    }
    json_path = out_dir / "orb_experiment_configurations.json"
    json_path.write_text(json.dumps(json_payload, indent=2), encoding="utf-8")

    return {
        "orb_experiment_configurations.json": str(json_path),
        "orb_ablation_matrix.csv": str(matrix_path),
        "orb_counterfactual_rejections.csv": str(cf_path),
        "orb_benchmark_trades_candidates.csv": str(trades_path),
    }


class _TeeStdout:
    """Mirror stdout to an archive log file while preserving console output."""

    def __init__(self, primary: Any, log_file: Any) -> None:
        self._primary = primary
        self._log_file = log_file

    def write(self, data: str) -> int:
        self._primary.write(data)
        self._log_file.write(data)
        return len(data)

    def flush(self) -> None:
        self._primary.flush()
        self._log_file.flush()


def main() -> None:
    out_dir = BACKEND_DIR / "research_outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = out_dir / "orb_174_run_stdout.txt"
    orig_stdout = sys.stdout
    with stdout_path.open("w", encoding="utf-8") as log_fh:
        sys.stdout = _TeeStdout(orig_stdout, log_fh)
        try:
            t0 = time.perf_counter()
            hashes = verify_control_immutability()
            print("Verified v0.2 & v2.2 SHA-256 immutability + source provenance hashes.")

            ltf_15m, htf_30m = asyncio.run(load_frozen_candles())
            print(f"Loaded NIFTY 50 candles: 15m={len(ltf_15m)}, 30m={len(htf_30m)} ({time.perf_counter() - t0:.2f}s)")

            syn_cfg = build_frozen_config("synthetic_index")
            fut_cfg = build_frozen_config("nifty_futures")

            plan = build_experiment_plan()
            results_by_code: dict[str, dict[str, Any]] = {}
            ordered_codes: list[str] = []

            for idx, exp in enumerate(plan, start=1):
                code = exp["code"]
                run, strat_inst, summary, extra = execute_single_spec(exp, ltf_15m, htf_30m, syn_cfg)
                results_by_code[code] = {
                    "exp": exp,
                    "run": run,
                    "summary": summary,
                    "extra": extra,
                }
                ordered_codes.append(code)
                if idx % 20 == 0 or exp["tier"] in ("control", "baseline"):
                    print(
                        f"[{idx:03d}/{len(plan):03d}] {code:<18} | Trades={summary['trades']:3d} | "
                        f"Net=INR {summary['net_pnl']:10.2f} | WR={summary['win_rate_pct']:5.2f}% | "
                        f"PF={summary['profit_factor']:4.2f} | FB+NFT={summary['fb_plus_nft_rate_pct']:5.2f}% | "
                        f"ExpR={summary['expectancy_r']:+.3f}R"
                    )

            # Select Combined Candidates strictly using 2022-2023 Discovery + 2024 & 2025 Validation (never reading 2026!)
            wf_candidates = select_walk_forward_candidates(results_by_code)
            for exp in wf_candidates:
                code = exp["code"]
                run, strat_inst, summary, extra = execute_single_spec(exp, ltf_15m, htf_30m, syn_cfg)
                results_by_code[code] = {
                    "exp": exp,
                    "run": run,
                    "summary": summary,
                    "extra": extra,
                }
                ordered_codes.append(code)
                pcf = extra["counterfactuals"]["portfolio_constrained"]
                print(
                    f"[CAND] {code:<18} | {exp['desc']} | Trades={summary['trades']:3d} | "
                    f"Net=INR {summary['net_pnl']:10.2f} | WR={summary['win_rate_pct']:5.2f}% | "
                    f"PF={summary['profit_factor']:4.2f} | FB+NFT={summary['fb_plus_nft_rate_pct']:5.2f}% | "
                    f"2026_Holdout_R={summary['walk_forward']['holdout_2026']['expectancy_r']:+.3f}R | "
                    f"PortCF_Exec={pcf['executable_opportunities']} (NetSaved=INR {pcf['net_value_saved_inr']:+.2f})"
                )

            # Compute pair-wise ablation comparisons against each experiment's designated reference run
            for code in ordered_codes:
                ref_code = results_by_code[code]["exp"].get("ref_code")
                if ref_code and ref_code in results_by_code:
                    grp = results_by_code[code]["exp"]["group"]
                    if grp == "5.1_Ablation" and code != "V23-A":
                        results_by_code[code]["ablation_pair"] = compare_ablation_pair(
                            reference_run=results_by_code[code]["run"],
                            candidate_run=results_by_code["V23-A"]["run"],
                        )
                    else:
                        results_by_code[code]["ablation_pair"] = compare_ablation_pair(
                            reference_run=results_by_code[ref_code]["run"],
                            candidate_run=results_by_code[code]["run"],
                        )

            # Run Gate 0 alignment + S1 overlap + WF1 preset parity audits
            audits = run_gate0_and_s1_audits(ltf_15m, htf_30m, syn_cfg, results_by_code)
            print("\n--- Gate 0 Completed-HTF 30m EMA Bucket Alignment Audit ---")
            for m_key, m_val in audits["gate0_htf_ema_alignment"].items():
                mwf = m_val["walk_forward"]
                print(
                    f"S3 ({m_key:<14}) | Parity={m_val['setup_candles_vs_none_identical']} | "
                    f"Trades={m_val['trades']:2d} | Net=INR {m_val['net_pnl']:10.2f} | PF={m_val['profit_factor']:4.2f} | "
                    f"MaxDD={m_val['max_drawdown_pct']:4.2f}% | FB+NFT={m_val['fb_plus_nft_rate_pct']:5.2f}% | "
                    f"22-23={mwf['discovery_2022_2023']['expectancy_r']:+.3f}R, "
                    f"24={mwf['val1_2024']['expectancy_r']:+.3f}R, "
                    f"25={mwf['val2_2025']['expectancy_r']:+.3f}R, "
                    f"26={mwf['holdout_2026']['expectancy_r']:+.3f}R"
                )

            # Phase 6 Statutory Cost Robustness Check (synthetic_index vs nifty_futures)
            statutory_codes = [
                "CTRL-V02", "CTRL-V22",
                "S1-BASE", "S1-CANDIDATE",
                "S2-BASE", "S2-CANDIDATE",
                "S3-BASE", "S3-CANDIDATE",
                "S4-BASE", "S4-CANDIDATE",
                "V23-A", "S5-CANDIDATE",
            ]
            statutory_check: dict[str, dict[str, Any]] = {}
            print("\n--- Statutory Futures Cost Robustness Check (nifty_futures vs synthetic_index) ---")
            for code in statutory_codes:
                exp = results_by_code[code]["exp"]
                fut_run, _, fut_sum, _ = execute_single_spec(exp, ltf_15m, htf_30m, fut_cfg)
                syn_sum = results_by_code[code]["summary"]
                syn_charges = round(sum(t.brokerage_and_costs for t in results_by_code[code]["run"].trades), 2)
                fut_charges = round(sum(t.brokerage_and_costs for t in fut_run.trades), 2)
                statutory_check[code] = {
                    "description": exp["desc"],
                    "trades": syn_sum["trades"],
                    "synthetic_net_pnl": syn_sum["net_pnl"],
                    "synthetic_total_charges": syn_charges,
                    "synthetic_expectancy_r": syn_sum["expectancy_r"],
                    "synthetic_pf": syn_sum["profit_factor"],
                    "futures_net_pnl": fut_sum["net_pnl"],
                    "futures_total_charges": fut_charges,
                    "futures_statutory_extra_charges": round(fut_charges - syn_charges, 2),
                    "futures_expectancy_r": fut_sum["expectancy_r"],
                    "futures_pf": fut_sum["profit_factor"],
                    "futures_max_dd_pct": fut_sum["max_drawdown_pct"],
                    "futures_holdout_2026_net_pnl": fut_sum["walk_forward"]["holdout_2026"]["net_pnl"],
                    "futures_holdout_2026_exp_r": fut_sum["walk_forward"]["holdout_2026"]["expectancy_r"],
                }
                print(
                    f"{code:<15} | SynNet=INR {syn_sum['net_pnl']:10.2f} (PF {syn_sum['profit_factor']:4.2f}) | "
                    f"FutNet=INR {fut_sum['net_pnl']:10.2f} (PF {fut_sum['profit_factor']:4.2f}, Charges=INR {fut_charges:9.2f})"
                )

            ctrl_snap = results_by_code["S1-BASE"]["run"].config_snapshot
            data_hashes = {
                "ltf_15m_candles_count": len(ltf_15m),
                "htf_30m_candles_count": len(htf_30m),
                "ltf_15m_data_hash": str(ctrl_snap.get("data_hash")),
                "htf_30m_setup_data_hash": str(ctrl_snap.get("setup_data_hash")),
            }

            exported = export_research_outputs(
                out_dir=out_dir,
                hashes=hashes,
                data_hashes=data_hashes,
                ordered_codes=ordered_codes,
                results_by_code=results_by_code,
                statutory_check=statutory_check,
                audits=audits,
            )
            exported["orb_174_run_stdout.txt"] = str(stdout_path)
            verify_control_immutability()
            elapsed = time.perf_counter() - t0
            print(
                f"\nCompleted {len(ordered_codes)} experiments ({len(plan)} baseline/ablation + {len(wf_candidates)} WF candidates) "
                f"+ {len(statutory_codes)} statutory futures runs in {elapsed:.2f}s."
            )
            for k, p in exported.items():
                print(f"Exported {k} -> {p}")
        finally:
            sys.stdout.flush()
            sys.stdout = orig_stdout


if __name__ == "__main__":
    main()
