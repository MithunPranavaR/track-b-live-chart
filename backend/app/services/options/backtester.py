"""Options Lab — Event-Driven Historical Option-Premium Backtest Engine.

Executes directional strategy signals against actual historical CE/PE option contract
premium candles (never underlying index points), enforcing point-in-time contract
selection, lot-size/freeze-quantity constraints, tick rounding, gap & intrabar
collision rules, and date-effective Indian Options statutory charges.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

from app.schemas.options import OptionBacktestConfigIn
from app.services.options.contract_selector import (
    map_signal_direction_to_option_type,
    select_option_contract_at_signal,
)
from app.services.options.cost_model import (
    COST_MODEL_VERSION,
    calculate_options_trading_costs_breakdown,
)
from app.services.options.greeks import calculate_modelled_greeks
from app.services.options.provider import UpstoxOptionsProvider, get_options_provider
from app.services.strategies import BaseStrategy, Signal, get_strategy_engine
from app.storage.database import (
    get_cached_candles,
    get_strategy,
    save_option_backtest_run,
)

IST = ZoneInfo("Asia/Kolkata")
INTRADAY_EXIT_TIME = dt_time(15, 15)


def round_to_tick(price: float, tick_size: float = 0.05) -> float:
    tick = max(0.01, float(tick_size or 0.05))
    return round(round(max(tick, float(price)) / tick) * tick, 2)


def compute_adverse_slippage(
    reference_premium: float,
    tick_size: float,
    config: OptionBacktestConfigIn,
    *,
    is_buy: bool,
) -> tuple[float, float]:
    """Return `(fill_premium, per_unit_slippage_inr)` under the configured execution model."""
    model = str(config.execution_model or "NEXT_BAR_OPEN_WITH_SLIPPAGE").upper()
    if model == "FIXED_TICK_SLIPPAGE":
        slip = float(config.slippage_ticks) * max(0.01, tick_size)
    elif model == "FIXED_PERCENT_SLIPPAGE":
        slip = reference_premium * (float(config.slippage_pct) / 100.0)
    elif model == "CONSERVATIVE_SPREAD_PROXY":
        # Half-spread adverse cost + base tick impact (explicitly tagged as a simulation assumption)
        slip = reference_premium * (float(config.spread_proxy_pct) / 200.0) + max(0.05, tick_size)
    else:  # NEXT_BAR_OPEN_WITH_SLIPPAGE
        slip = float(config.slippage_points)

    raw_fill = (reference_premium + slip) if is_buy else max(tick_size, reference_premium - slip)
    fill_prem = round_to_tick(raw_fill, tick_size)
    actual_slip = abs(fill_prem - reference_premium)
    return fill_prem, round(actual_slip, 4)


def _compute_fingerprint(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def resolve_underlying_strategy(
    strategy_id: str,
    parameters_override: dict[str, Any] | None = None,
) -> tuple[BaseStrategy, str, int]:
    """Resolve an existing Market Lab strategy without copying or mutating strategy logic."""
    rec = None
    try:
        rec = get_strategy(strategy_id)
        if rec is None and not strategy_id.startswith("strat_"):
            rec = get_strategy(f"strat_{strategy_id}")
        if rec is None and strategy_id.startswith("strat_"):
            rec = get_strategy(strategy_id[6:])
        if rec is None and strategy_id in ("orb_pdh_pdl", "india_orb_pdh_pdl"):
            rec = get_strategy("strat_india_orb_pdh_pdl")
        if rec is None and strategy_id in ("inverse_orb_pdh_pdl", "inverse_india_orb_pdh_pdl"):
            rec = get_strategy("strat_inverse_india_orb_pdh_pdl")
        if rec is None and strategy_id in ("ema_pullback", "ema_trend_pullback"):
            rec = get_strategy("strat_ema_trend_pullback")
        if rec is None and strategy_id in ("inverse_ema_pullback", "inverse_ema_trend_pullback"):
            rec = get_strategy("strat_inverse_ema_pullback")
    except Exception as exc:
        logger.warning("Could not query StrategyRecord from database (%s); using built-in strategy catalog", exc)
        rec = None

    if rec is not None:
        strat_type = str(rec.get("strategy_type") or "ema_pullback")
        strat_name = str(rec.get("name") or strategy_id)
        strat_ver = int(rec.get("version") or 1)
        params = dict(rec.get("parameters") or {})
    else:
        mapping = {
            "strat_ema_trend_pullback": ("ema_pullback", "NIFTY 20/50 EMA Trend Pullback"),
            "ema_pullback": ("ema_pullback", "NIFTY 20/50 EMA Trend Pullback"),
            "strat_inverse_ema_pullback": ("inverse_ema_pullback", "NIFTY Inverse 20/50 EMA Pullback"),
            "inverse_ema_pullback": ("inverse_ema_pullback", "NIFTY Inverse 20/50 EMA Pullback"),
            "strat_india_orb_pdh_pdl": ("india_orb_pdh_pdl", "India 15m ORB + PDH/PDL Strategy"),
            "india_orb_pdh_pdl": ("india_orb_pdh_pdl", "India 15m ORB + PDH/PDL Strategy"),
            "orb_pdh_pdl": ("india_orb_pdh_pdl", "India 15m ORB + PDH/PDL Strategy"),
            "strat_inverse_india_orb_pdh_pdl": ("inverse_india_orb_pdh_pdl", "India 15m ORB + PDH/PDL Strategy (Inverse)"),
            "inverse_india_orb_pdh_pdl": ("inverse_india_orb_pdh_pdl", "India 15m ORB + PDH/PDL Strategy (Inverse)"),
            "inverse_orb_pdh_pdl": ("inverse_india_orb_pdh_pdl", "India 15m ORB + PDH/PDL Strategy (Inverse)"),
            "strat_orb_version1": ("orb_version1", "ORB-version1"),
            "orb_version1": ("orb_version1", "ORB-version1"),
            "strat_inverse_orb_version1": ("inverse_orb_version1", "ORB-version1 (Inverse)"),
            "inverse_orb_version1": ("inverse_orb_version1", "ORB-version1 (Inverse)"),
            "strat_orb_baseline": ("orb_baseline", "ORB Baseline v0.1 (Unconstrained)"),
            "orb_baseline": ("orb_baseline", "ORB Baseline v0.1 (Unconstrained)"),
            "strat_inverse_orb_baseline": ("inverse_orb_baseline", "ORB Baseline v0.1 (Unconstrained) (Inverse)"),
            "inverse_orb_baseline": ("inverse_orb_baseline", "ORB Baseline v0.1 (Unconstrained) (Inverse)"),
            "strat_orb_version2": ("orb_version2", "ORB Multi-Timeframe v0.2"),
            "orb_version2": ("orb_version2", "ORB Multi-Timeframe v0.2"),
            "strat_inverse_orb_version2": ("inverse_orb_version2", "ORB Multi-Timeframe v0.2 (Inverse)"),
            "inverse_orb_version2": ("inverse_orb_version2", "ORB Multi-Timeframe v0.2 (Inverse)"),
            "strat_orb_version2_2": ("orb_version2_2", "ORB Multi-Timeframe v2.2"),
            "orb_version2_2": ("orb_version2_2", "ORB Multi-Timeframe v2.2"),
            "strat_inverse_orb_version2_2": ("inverse_orb_version2_2", "ORB Multi-Timeframe v2.2 (Inverse)"),
            "inverse_orb_version2_2": ("inverse_orb_version2_2", "ORB Multi-Timeframe v2.2 (Inverse)"),
            "strat_orb_v2_code_fixes": ("orb_version2_code_fixes", "OrbVersion2Strategy_CodeFixes"),
            "orb_version2_code_fixes": ("orb_version2_code_fixes", "OrbVersion2Strategy_CodeFixes"),
            "strat_inverse_orb_v2_code_fixes": ("inverse_orb_version2_code_fixes", "OrbVersion2Strategy_CodeFixes (Inverse)"),
            "inverse_orb_version2_code_fixes": ("inverse_orb_version2_code_fixes", "OrbVersion2Strategy_CodeFixes (Inverse)"),
            "strat_orb_v2_chart_reveals": ("orb_version2_chart_reveals", "OrbVersion2Strategy_ChartReveals"),
            "orb_version2_chart_reveals": ("orb_version2_chart_reveals", "OrbVersion2Strategy_ChartReveals"),
            "strat_inverse_orb_v2_chart_reveals": ("inverse_orb_version2_chart_reveals", "OrbVersion2Strategy_ChartReveals (Inverse)"),
            "inverse_orb_version2_chart_reveals": ("inverse_orb_version2_chart_reveals", "OrbVersion2Strategy_ChartReveals (Inverse)"),
            "strat_orb_v2_failed_breakouts": ("orb_version2_failed_breakouts", "OrbVersion2Strategy_FailedBreakouts"),
            "orb_version2_failed_breakouts": ("orb_version2_failed_breakouts", "OrbVersion2Strategy_FailedBreakouts"),
            "strat_inverse_orb_v2_failed_breakouts": ("inverse_orb_version2_failed_breakouts", "OrbVersion2Strategy_FailedBreakouts (Inverse)"),
            "inverse_orb_version2_failed_breakouts": ("inverse_orb_version2_failed_breakouts", "OrbVersion2Strategy_FailedBreakouts (Inverse)"),
            "strat_orb_v2_directional_timing": ("orb_version2_directional_timing", "OrbVersion2Strategy_DirectionalTiming"),
            "orb_version2_directional_timing": ("orb_version2_directional_timing", "OrbVersion2Strategy_DirectionalTiming"),
            "strat_inverse_orb_v2_directional_timing": ("inverse_orb_version2_directional_timing", "OrbVersion2Strategy_DirectionalTiming (Inverse)"),
            "inverse_orb_version2_directional_timing": ("inverse_orb_version2_directional_timing", "OrbVersion2Strategy_DirectionalTiming (Inverse)"),
            "strat_orb_version2_3": ("orb_version2_3", "ORB Multi-Timeframe v2.3"),
            "orb_version2_3": ("orb_version2_3", "ORB Multi-Timeframe v2.3"),
            "strat_inverse_orb_version2_3": ("inverse_orb_version2_3", "ORB Multi-Timeframe v2.3 (Inverse)"),
            "inverse_orb_version2_3": ("inverse_orb_version2_3", "ORB Multi-Timeframe v2.3 (Inverse)"),
            "strat_orb_v2_failed_wf1": ("orb_v2_failed_wf1", "ORB FailedBreakouts WF v1"),
            "orb_v2_failed_wf1": ("orb_v2_failed_wf1", "ORB FailedBreakouts WF v1"),
            "strat_inverse_orb_v2_failed_wf1": ("inverse_orb_v2_failed_wf1", "ORB FailedBreakouts WF v1 (Inverse)"),
            "inverse_orb_v2_failed_wf1": ("inverse_orb_v2_failed_wf1", "ORB FailedBreakouts WF v1 (Inverse)"),
            "strat_orb_v2_timing_wf1": ("orb_v2_timing_wf1", "ORB DirectionalTiming WF v1"),
            "orb_v2_timing_wf1": ("orb_v2_timing_wf1", "ORB DirectionalTiming WF v1"),
            "strat_inverse_orb_v2_timing_wf1": ("inverse_orb_v2_timing_wf1", "ORB DirectionalTiming WF v1 (Inverse)"),
            "inverse_orb_v2_timing_wf1": ("inverse_orb_v2_timing_wf1", "ORB DirectionalTiming WF v1 (Inverse)"),
            "strat_orb_v2_3_pruned_wf1": ("orb_v2_3_pruned_wf1", "ORB Multi-Timeframe v2.3 Pruned WF v1"),
            "orb_v2_3_pruned_wf1": ("orb_v2_3_pruned_wf1", "ORB Multi-Timeframe v2.3 Pruned WF v1"),
            "strat_inverse_orb_v2_3_pruned_wf1": ("inverse_orb_v2_3_pruned_wf1", "ORB Multi-Timeframe v2.3 Pruned WF v1 (Inverse)"),
            "inverse_orb_v2_3_pruned_wf1": ("inverse_orb_v2_3_pruned_wf1", "ORB Multi-Timeframe v2.3 Pruned WF v1 (Inverse)"),
            "strat_vwap_mean_reversion": ("vwap_reversion", "NIFTY Intraday VWAP Reversion"),
            "vwap_reversion": ("vwap_reversion", "NIFTY Intraday VWAP Reversion"),
        }
        strat_type, strat_name = mapping.get(strategy_id, (strategy_id, strategy_id))
        strat_ver = 1
        params = {}

    if parameters_override:
        params.update(parameters_override)

    engine = get_strategy_engine(strat_type, params)
    return engine, strat_name, strat_ver


def run_options_backtest(
    config: OptionBacktestConfigIn,
    *,
    provider: UpstoxOptionsProvider | None = None,
    underlying_candles: list[dict[str, Any]] | None = None,
    contracts_override: list[dict[str, Any]] | None = None,
    option_candles_by_key: dict[str, list[dict[str, Any]]] | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Execute a complete historical option-premium backtest."""
    opt_provider = provider or get_options_provider()
    strategy, strategy_name, strategy_version = resolve_underlying_strategy(
        config.strategy_id, config.parameters_override
    )

    # 1. Load Underlying Candles (include warm-up window prior to start_date for EMA/indicators)
    warmup_start = config.start_date - timedelta(days=15)
    if underlying_candles is None:
        try:
            from app.services.market_data import get_historical_candles
            underlying_candles, _ = get_historical_candles(
                config.underlying_key,
                config.signal_timeframe,
                warmup_start,
                config.end_date,
            )
        except Exception as exc:
            logger.warning(
                "Could not fetch historical candles via market_data (%s); falling back to cached candles",
                exc,
            )
            underlying_candles = get_cached_candles(
                config.underlying_key,
                config.signal_timeframe,
                warmup_start,
                config.end_date,
            )
    underlying_candles = sorted(underlying_candles or [], key=lambda c: int(c["time"]))

    # Map underlying candle by timestamp for underlying invalidation checks
    underlying_by_time: dict[int, dict[str, Any]] = {int(c["time"]): c for c in underlying_candles}

    # 2. Load Available Option Contracts
    upstox_plus_required = False
    if contracts_override is not None:
        available_contracts = list(contracts_override)
        contract_source = "test_fixture"
    else:
        c_res = opt_provider.fetch_option_contracts(config.underlying_key)
        available_contracts = list(c_res.get("contracts") or [])
        contract_source = str(c_res.get("source") or "upstox")

        # If fixed_expiry_date or historical period predates active contracts, probe expired contracts API
        active_exps = sorted({str(c.get("expiry") or "")[:10] for c in available_contracts if c.get("expiry")})
        earliest_active_exp = date.fromisoformat(active_exps[0]) if active_exps else date(2099, 1, 1)
        if config.start_date < earliest_active_exp - timedelta(days=65):
            exp_probe = opt_provider.fetch_expiries(config.underlying_key)
            if not exp_probe.get("upstox_plus_entitled", False):
                upstox_plus_required = True

    # 3. Generate Underlying Signals on Underlying Candles
    raw_signals: list[Signal] = []
    if underlying_candles:
        if hasattr(strategy, "generate_multi_timeframe_signals"):
            setup_tf = str(getattr(strategy, "parameters", {}).get("setup_timeframe", "15m")).lower()
            setup_candles = None
            try:
                from app.services.market_data import get_historical_candles
                setup_candles, _ = get_historical_candles(
                    config.underlying_key,
                    setup_tf,
                    warmup_start,
                    config.end_date,
                )
            except Exception:
                setup_candles = get_cached_candles(config.underlying_key, setup_tf, warmup_start, config.end_date)

            try:
                raw_signals = strategy.generate_multi_timeframe_signals(
                    setup_candles=setup_candles or underlying_candles,
                    entry_candles=underlying_candles,
                    symbol=config.underlying_symbol,
                )
            except Exception as exc:
                logger.warning("MTF signal generation encountered exception (%s); falling back to generate_signals", exc)
                raw_signals = strategy.generate_signals(underlying_candles, symbol=config.underlying_symbol)
        else:
            raw_signals = strategy.generate_signals(underlying_candles, symbol=config.underlying_symbol)

    # Filter signals strictly within [config.start_date, config.end_date]
    eligible_signals: list[Signal] = []
    for sig in raw_signals:
        sig_dt = datetime.fromtimestamp(int(sig.candle_time), tz=timezone.utc).astimezone(IST).date()
        if config.start_date <= sig_dt <= config.end_date:
            eligible_signals.append(sig)

    eligible_signals.sort(key=lambda s: int(s.candle_time))

    # 4. Event-Driven Option Selection & Premium Execution Loop
    capital = float(config.initial_capital)
    peak_capital = capital
    max_dd_amount = 0.0
    max_dd_pct = 0.0

    closed_trades: list[dict[str, Any]] = []
    skipped_signals: list[dict[str, Any]] = []
    rejection_breakdown: dict[str, int] = {}
    equity_curve: list[dict[str, Any]] = []
    loaded_option_candles: dict[str, list[dict[str, Any]]] = dict(option_candles_by_key or {})
    contract_candle_meta: dict[str, dict[str, Any]] = {}
    contracts_used: set[str] = set()
    total_option_candles_evaluated = 0
    ambiguous_collision_count = 0

    def record_rejection(sig: Signal, reason: str, details: str, contract_key: str | None = None) -> None:
        rejection_breakdown[reason] = rejection_breakdown.get(reason, 0) + 1
        sig_dt = datetime.fromtimestamp(int(sig.candle_time), tz=timezone.utc).astimezone(IST)
        skipped_signals.append(
            {
                "signal_number": len(skipped_signals) + 1,
                "signal_time": int(sig.candle_time),
                "signal_timestamp_ist": sig_dt.strftime("%Y-%m-%d %H:%M:%S IST"),
                "session_date": sig_dt.date().isoformat(),
                "direction": sig.direction,
                "spot_price": round(float(sig.entry_price), 2),
                "instrument_key": contract_key,
                "reason": reason,
                "details": details,
            }
        )

    active_exit_time: int = 0
    trades_per_day: dict[date, int] = {}

    for sig in eligible_signals:
        sig_time = int(sig.candle_time)
        sig_dt_ist = datetime.fromtimestamp(sig_time, tz=timezone.utc).astimezone(IST)
        sig_date = sig_dt_ist.date()
        sig_spot = float(sig.entry_price)

        # Single active position constraint (prevent overlapping trades unless prior position exited)
        if sig_time < active_exit_time:
            record_rejection(sig, "IN_OPEN_OPTION_POSITION", "Previous option position is still open at signal time.")
            continue

        if trades_per_day.get(sig_date, 0) >= config.max_trades_per_day:
            record_rejection(sig, "MAX_TRADES_PER_DAY_REACHED", f"Reached daily limit of {config.max_trades_per_day} option trades.")
            continue

        # Map LONG/SHORT signal to CE/PE long option purchase
        opt_type, map_err = map_signal_direction_to_option_type(sig.direction, config.direction_mapping)
        if opt_type is None:
            record_rejection(sig, map_err or "DIRECTION_FILTERED", f"Signal direction {sig.direction} filtered by {config.direction_mapping}.")
            continue

        # Select tradable historical contract at signal timestamp T
        contract, sel_err = select_option_contract_at_signal(
            available_contracts,
            signal_date=sig_date,
            signal_spot_price=sig_spot,
            option_type=opt_type,
            expiry_policy=config.expiry_policy,
            fixed_expiry_date=config.fixed_expiry_date,
            min_dte=config.min_dte,
            max_dte=config.max_dte,
            strike_selection=config.strike_selection,
            strike_offset_steps=config.strike_offset_steps,
            target_premium=config.target_premium,
        )
        if contract is None:
            err_code = "UPSTOX_PLUS_ENTITLEMENT_REQUIRED" if upstox_plus_required else (sel_err or "EXPIRED_CONTRACT_NOT_FOUND")
            record_rejection(
                sig,
                err_code,
                f"No valid {opt_type} contract found for spot {sig_spot:.2f} on {sig_date.isoformat()} ({err_code}).",
            )
            continue

        ik = str(contract["instrument_key"])
        exp_date = date.fromisoformat(str(contract["expiry"])[:10])
        lot_size = int(contract.get("lot_size") or 65)
        tick_size = float(contract.get("tick_size") or 0.05)
        freeze_qty = int(contract.get("freeze_quantity") or 1800)

        if lot_size <= 0:
            record_rejection(sig, "INVALID_LOT_SIZE", f"Contract {ik} has invalid lot_size={lot_size}.", ik)
            continue

        # Fetch or lookup historical option premium candles for this contract (clamped to contract's active trading window)
        last_fetch_err_code: str | None = None
        if ik not in loaded_option_candles:
            contract_fetch_start = max(
                config.start_date - timedelta(days=3),
                sig_date - timedelta(days=2),
                exp_date - timedelta(days=65),
            )
            contract_fetch_end = max(
                contract_fetch_start,
                min(exp_date, config.end_date + timedelta(days=1)),
            )
            fetch_res = opt_provider.fetch_option_contract_candles(
                ik,
                config.option_timeframe,
                contract_fetch_start,
                contract_fetch_end,
                expiry_date=exp_date,
                is_expired_contract=bool(contract.get("is_expired", False)),
            )
            last_fetch_err_code = fetch_res.get("error_code")
            candles_retrieved = list(fetch_res.get("candles") or [])
            loaded_option_candles[ik] = candles_retrieved

            c_source = str(fetch_res.get("source") or "unknown")
            is_fix = c_source in ("test_fixture", "demo_fixture") or contracts_override is not None
            c_fingerprint = _compute_fingerprint(
                {"ik": ik, "len": len(candles_retrieved), "first": candles_retrieved[0]["time"] if candles_retrieved else 0}
            )
            api_endpoint_used = (
                f"https://api.upstox.com/v2/expired-instruments/historical-candle/{ik}/..."
                if bool(contract.get("is_expired", False))
                else f"https://api.upstox.com/v3/historical-candle/{ik}/..."
            )
            contract_candle_meta[ik] = {
                "candle_source": c_source,
                "api_endpoint": api_endpoint_used if not is_fix else "test_demo_fixture",
                "candle_min_date": candles_retrieved[0].get("time") if candles_retrieved else None,
                "candle_max_date": candles_retrieved[-1].get("time") if candles_retrieved else None,
                "candle_count": len(candles_retrieved),
                "data_fingerprint": c_fingerprint,
                "cache_status": "CACHE_HIT" if "cache" in c_source else ("FIXTURE" if is_fix else "CACHE_MISS_UPSTREAM_FETCH"),
                "is_fixture": is_fix,
            }

        opt_candles = loaded_option_candles.get(ik) or []
        if ik not in contract_candle_meta:
            is_fix = contracts_override is not None or option_candles_by_key is not None
            contract_candle_meta[ik] = {
                "candle_source": "test_fixture" if is_fix else "preloaded_candles",
                "api_endpoint": "test_demo_fixture" if is_fix else "preloaded_candles",
                "candle_min_date": opt_candles[0].get("time") if opt_candles else None,
                "candle_max_date": opt_candles[-1].get("time") if opt_candles else None,
                "candle_count": len(opt_candles),
                "data_fingerprint": _compute_fingerprint({"ik": ik, "cnt": len(opt_candles)}),
                "cache_status": "FIXTURE" if is_fix else "CACHE_HIT",
                "is_fixture": is_fix,
            }

        if not opt_candles:
            err_code = (
                last_fetch_err_code
                if last_fetch_err_code == "RATE_LIMIT_EXCEEDED"
                else ("UPSTOX_PLUS_ENTITLEMENT_REQUIRED" if upstox_plus_required else "OPTION_CANDLES_UNAVAILABLE")
            )
            record_rejection(sig, err_code, f"No option premium candles available for {contract.get('trading_symbol')} ({ik}).", ik)
            continue

        # Identify the next eligible option execution candle strictly after signal candle open `sig_time`
        entry_idx: int | None = None
        for idx, oc in enumerate(opt_candles):
            oc_time = int(oc["time"])
            oc_dt = datetime.fromtimestamp(oc_time, tz=timezone.utc).astimezone(IST)
            if oc_time > sig_time and oc_dt.date() == sig_date:
                if config.intraday_squareoff and oc_dt.time() >= INTRADAY_EXIT_TIME:
                    break
                entry_idx = idx
                break

        if entry_idx is None:
            record_rejection(
                sig,
                "MISSING_NEXT_EXECUTABLE_CANDLE",
                f"No eligible next-bar option candle found on {sig_date.isoformat()} after signal time.",
                ik,
            )
            continue

        entry_candle = opt_candles[entry_idx]
        entry_time = int(entry_candle["time"])
        raw_entry_open = float(entry_candle["open"])
        entry_vol = int(entry_candle.get("volume") or 0)
        entry_oi = int(entry_candle.get("open_interest") or 0)

        if raw_entry_open <= 0:
            record_rejection(sig, "INVALID_OPTION_PREMIUM", f"Option open premium <= 0 ({raw_entry_open}).", ik)
            continue
        if config.min_option_volume > 0 and entry_vol < config.min_option_volume:
            record_rejection(
                sig,
                "INSUFFICIENT_OPTION_LIQUIDITY",
                f"Option candle volume ({entry_vol}) < min_option_volume ({config.min_option_volume}).",
                ik,
            )
            continue
        if config.min_option_oi > 0 and entry_oi < config.min_option_oi:
            record_rejection(
                sig,
                "INSUFFICIENT_OPTION_LIQUIDITY",
                f"Option open interest ({entry_oi}) < min_option_oi ({config.min_option_oi}).",
                ik,
            )
            continue

        entry_premium, entry_slip_unit = compute_adverse_slippage(
            raw_entry_open, tick_size, config, is_buy=True
        )

        # Compute Option Premium Stop-Loss and Target
        if config.stop_loss_mode == "points":
            stop_dist = min(entry_premium - tick_size, float(config.premium_stop_loss_points))
        else:
            stop_dist = entry_premium * (float(config.premium_stop_loss_pct) / 100.0)
        stop_dist = max(tick_size, stop_dist)
        initial_stop_premium = round_to_tick(max(tick_size, entry_premium - stop_dist), tick_size)
        actual_stop_dist = max(tick_size, entry_premium - initial_stop_premium)

        if config.target_mode == "points":
            target_dist = float(config.premium_target_points)
        elif config.target_mode == "pct":
            target_dist = entry_premium * (float(config.premium_target_pct) / 100.0)
        else:  # "rr"
            target_dist = actual_stop_dist * float(config.risk_reward_ratio)
        target_premium = round_to_tick(entry_premium + max(tick_size, target_dist), tick_size)

        # Calculate Lots & Quantity from Historical Lot Size
        one_lot_premium_cost = entry_premium * lot_size
        est_one_lot_charges = calculate_options_trading_costs_breakdown(
            buy_execution_date=sig_date,
            sell_execution_date=sig_date,
            buy_execution_price=entry_premium,
            sell_execution_price=entry_premium,
            quantity=lot_size,
            brokerage_per_order=config.brokerage_per_order,
        )["total_costs"]
        one_lot_total_cash = one_lot_premium_cost + est_one_lot_charges

        max_affordable_lots = int(capital // max(1.0, one_lot_total_cash))
        if max_affordable_lots < 1:
            record_rejection(
                sig,
                "INSUFFICIENT_CAPITAL_FOR_ONE_LOT",
                f"1 lot of {contract.get('trading_symbol')} requires ₹{one_lot_total_cash:,.2f} (available capital ₹{capital:,.2f}).",
                ik,
            )
            continue

        if config.sizing_mode == "fixed_lots":
            desired_lots = int(config.fixed_lots)
        elif config.sizing_mode == "capital_pct":
            alloc_cap = capital * (float(config.capital_pct_per_trade) / 100.0)
            desired_lots = max(1, int(alloc_cap // max(1.0, one_lot_total_cash)))
        elif config.sizing_mode == "fixed_capital_per_trade":
            desired_lots = max(1, int(float(config.fixed_capital_per_trade) // max(1.0, one_lot_total_cash)))
        else:  # risk_pct
            risk_budget = capital * (float(config.risk_pct_per_trade) / 100.0)
            risk_per_lot = actual_stop_dist * lot_size + est_one_lot_charges
            desired_lots = max(1, int(risk_budget // max(1.0, risk_per_lot)))

        max_freeze_lots = max(1, freeze_qty // lot_size)
        lots = max(1, min(desired_lots, max_affordable_lots, int(config.max_lots_per_trade), max_freeze_lots))
        quantity = lots * lot_size

        # Step through Option Premium Candles to simulate position lifecycle
        active_stop = initial_stop_premium
        if config.max_trade_loss_amount > 0 and quantity > 0:
            max_loss_stop = round_to_tick(
                max(tick_size, entry_premium - (float(config.max_trade_loss_amount) / quantity)),
                tick_size,
            )
            if max_loss_stop > active_stop:
                active_stop = max_loss_stop

        mfe_prem = 0.0
        mae_prem = 0.0
        exit_time = entry_time
        exit_premium = entry_premium
        exit_slip_unit = 0.0
        exit_reason = "END_OF_DAY"
        holding_bars = 1
        intrabar_collision = False

        for bar_offset, oc in enumerate(opt_candles[entry_idx:], start=1):
            c_time = int(oc["time"])
            c_dt = datetime.fromtimestamp(c_time, tz=timezone.utc).astimezone(IST)
            c_date = c_dt.date()
            c_open = float(oc["open"])
            c_high = float(oc["high"])
            c_low = float(oc["low"])
            c_close = float(oc["close"])
            holding_bars = bar_offset
            is_entry_bar = bar_offset == 1
            total_option_candles_evaluated += 1

            # 1. Forced pre-expiry exit check
            dte_now = (exp_date - c_date).days
            if config.exit_days_before_expiry > 0 and dte_now <= config.exit_days_before_expiry and not is_entry_bar:
                exit_premium, exit_slip_unit = compute_adverse_slippage(c_open, tick_size, config, is_buy=False)
                exit_time = c_time
                exit_reason = "EXPIRY_PRE_CLOSE"
                break

            # 2. Mandatory 15:15 IST Intraday Square-off at Open
            if config.intraday_squareoff and (c_date > sig_date or c_dt.time() >= INTRADAY_EXIT_TIME):
                ref_px = c_open if c_dt.time() >= INTRADAY_EXIT_TIME else c_close
                exit_premium, exit_slip_unit = compute_adverse_slippage(ref_px, tick_size, config, is_buy=False)
                exit_time = c_time
                exit_reason = "END_OF_DAY"
                break

            # 3. Evaluate Option-Premium Hard Stop & Target
            hit_stop = c_low <= active_stop
            hit_target = c_high >= target_premium
            stop_ref = active_stop if is_entry_bar else min(c_open, active_stop)
            target_ref = target_premium if is_entry_bar else max(c_open, target_premium)

            stop_label = (
                "BREAKEVEN_STOP"
                if active_stop >= entry_premium and (active_stop - entry_premium) <= tick_size * 4
                else (
                    "TRAILING_PREMIUM_STOP"
                    if active_stop > initial_stop_premium
                    else (
                        "MAX_LOSS_STOP"
                        if config.max_trade_loss_amount > 0 and active_stop > initial_stop_premium
                        else "PREMIUM_STOP_LOSS"
                    )
                )
            )

            if hit_stop and hit_target:
                intrabar_collision = True
                ambiguous_collision_count += 1
                if config.collision_policy == "conservative_stop_first" or c_close < c_open:
                    exit_premium, exit_slip_unit = compute_adverse_slippage(stop_ref, tick_size, config, is_buy=False)
                    exit_time = c_time
                    exit_reason = stop_label
                    break
                else:
                    exit_premium, exit_slip_unit = compute_adverse_slippage(target_ref, tick_size, config, is_buy=False)
                    exit_time = c_time
                    exit_reason = "PREMIUM_TARGET"
                    break
            elif hit_stop:
                exit_premium, exit_slip_unit = compute_adverse_slippage(stop_ref, tick_size, config, is_buy=False)
                exit_time = c_time
                exit_reason = stop_label
                break
            elif hit_target:
                exit_premium, exit_slip_unit = compute_adverse_slippage(target_ref, tick_size, config, is_buy=False)
                exit_time = c_time
                exit_reason = "PREMIUM_TARGET"
                break

            # Update MFE & MAE in option premium points
            mfe_prem = max(mfe_prem, max(0.0, c_high - entry_premium))
            mae_prem = max(mae_prem, max(0.0, entry_premium - c_low))

            # 4. Underlying Spot Invalidation Check (at candle close)
            if config.enable_underlying_invalidation and sig.stop_loss > 0:
                u_bar = underlying_by_time.get(c_time)
                if u_bar is not None:
                    u_close = float(u_bar["close"])
                    if (sig.direction == "LONG" and u_close <= float(sig.stop_loss)) or (
                        sig.direction == "SHORT" and u_close >= float(sig.stop_loss)
                    ):
                        exit_premium, exit_slip_unit = compute_adverse_slippage(c_close, tick_size, config, is_buy=False)
                        exit_time = c_time
                        exit_reason = "UNDERLYING_INVALIDATION"
                        break

            # 5. Time Stop / End of Day on Expiry
            if holding_bars >= config.max_holding_bars:
                exit_premium, exit_slip_unit = compute_adverse_slippage(c_close, tick_size, config, is_buy=False)
                exit_time = c_time
                exit_reason = "TIME_STOP"
                break

            if c_date == exp_date and c_dt.time() >= dt_time(15, 0):
                exit_premium, exit_slip_unit = compute_adverse_slippage(c_close, tick_size, config, is_buy=False)
                exit_time = c_time
                exit_reason = "EXPIRY_DAY_CLOSE"
                break

            # 6. Promote Break-Even / Trailing Stop for subsequent option bars
            gain_pct = ((mfe_prem / entry_premium) * 100.0) if entry_premium > 0 else 0.0
            if config.enable_breakeven_stop and gain_pct >= float(config.breakeven_trigger_pct):
                active_stop = max(active_stop, entry_premium)
            if config.enable_trailing_stop and gain_pct >= float(config.trailing_stop_activation_pct):
                locked_prem = round_to_tick(
                    entry_premium * (1.0 + float(config.trailing_stop_lock_pct) / 100.0),
                    tick_size,
                )
                active_stop = max(active_stop, locked_prem)

        # Finalize trade accounting
        contracts_used.add(ik)
        active_exit_time = exit_time
        trades_per_day[sig_date] = trades_per_day.get(sig_date, 0) + 1

        exit_dt_ist = datetime.fromtimestamp(exit_time, tz=timezone.utc).astimezone(IST)
        exit_date = exit_dt_ist.date()

        gross_pnl = round((exit_premium - entry_premium) * quantity, 2)
        slippage_cost = round((entry_slip_unit + exit_slip_unit) * quantity, 2)
        costs = calculate_options_trading_costs_breakdown(
            buy_execution_date=sig_date,
            sell_execution_date=exit_date,
            buy_execution_price=entry_premium,
            sell_execution_price=exit_premium,
            quantity=quantity,
            brokerage_per_order=config.brokerage_per_order,
        )
        total_costs = costs["total_costs"]
        net_pnl = round(gross_pnl - total_costs, 2)
        committed_capital = round(entry_premium * quantity, 2)
        return_pct = round((net_pnl / max(1.0, committed_capital)) * 100.0, 2)

        dte_entry = max(0, (exp_date - sig_date).days)
        dte_exit = max(0, (exp_date - exit_date).days)

        # Analytical Modelled Greeks at Entry (clearly labelled MODELLED_GREEKS with complete quantitative provenance)
        t_years_entry = max(1.0 / 365.0, (dte_entry + 0.5) / 365.0)
        entry_greeks = calculate_modelled_greeks(
            spot_price=sig_spot,
            strike_price=float(contract["strike_price"]),
            option_premium=entry_premium,
            option_type=opt_type,
            time_to_expiry_years=t_years_entry,
            calculation_timestamp=entry_time,
            dte=dte_entry,
            expiry_date=exp_date.isoformat(),
        )

        capital = round(capital + net_pnl, 2)
        peak_capital = max(peak_capital, capital)
        dd_amt = round(peak_capital - capital, 2)
        dd_pct = round((dd_amt / peak_capital) * 100.0, 2) if peak_capital > 0 else 0.0
        max_dd_amount = max(max_dd_amount, dd_amt)
        max_dd_pct = max(max_dd_pct, dd_pct)

        equity_curve.append(
            {
                "time": exit_time,
                "date": exit_dt_ist.date().isoformat(),
                "equity": capital,
                "net_pnl": round(capital - float(config.initial_capital), 2),
                "drawdown_pct": dd_pct,
                "trade_number": len(closed_trades) + 1,
            }
        )

        closed_trades.append(
            {
                "trade_number": len(closed_trades) + 1,
                "instrument_key": ik,
                "trading_symbol": str(contract.get("trading_symbol") or ik),
                "underlying_symbol": config.underlying_symbol,
                "option_type": opt_type,
                "moneyness": str(contract.get("moneyness") or "ATM"),
                "strike_price": float(contract["strike_price"]),
                "expiry_date": exp_date.isoformat(),
                "weekly": bool(contract.get("weekly", True)),
                "direction_signal": sig.direction,
                "signal_time": sig_time,
                "signal_timestamp_ist": sig_dt_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
                "signal_spot_price": round(sig_spot, 2),
                "entry_time": entry_time,
                "entry_timestamp_ist": datetime.fromtimestamp(entry_time, tz=timezone.utc)
                .astimezone(IST)
                .strftime("%Y-%m-%d %H:%M:%S IST"),
                "exit_time": exit_time,
                "exit_timestamp_ist": exit_dt_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
                "session_date": sig_date.isoformat(),
                "raw_entry_open_premium": round(raw_entry_open, 2),
                "entry_premium": entry_premium,
                "exit_premium": exit_premium,
                "stop_premium": initial_stop_premium,
                "target_premium": target_premium,
                "tick_size": tick_size,
                "lot_size": lot_size,
                "lots": lots,
                "quantity": quantity,
                "committed_capital": committed_capital,
                "gross_pnl": gross_pnl,
                "slippage_cost": slippage_cost,
                "brokerage": costs["brokerage"],
                "stt": costs["stt"],
                "exchange_charges": costs["exchange_charges"],
                "gst": costs["gst"],
                "sebi_fees": costs["sebi_fees"],
                "stamp_duty": costs["stamp_duty"],
                "ipft": costs["ipft"],
                "total_costs": total_costs,
                "net_pnl": net_pnl,
                "return_pct": return_pct,
                "exit_reason": exit_reason,
                "holding_bars": holding_bars,
                "dte_at_entry": dte_entry,
                "dte_at_exit": dte_exit,
                "mfe_premium": round(mfe_prem, 2),
                "mae_premium": round(mae_prem, 2),
                "greeks_source": entry_greeks["source"],
                "entry_greeks": entry_greeks,
                "contract_metadata": {
                    "instrument_key": ik,
                    "trading_symbol": str(contract.get("trading_symbol") or ik),
                    "underlying_key": config.underlying_key,
                    "underlying_symbol": config.underlying_symbol,
                    "option_type": opt_type,
                    "strike_price": float(contract["strike_price"]),
                    "expiry_date": exp_date.isoformat(),
                    "lot_size": lot_size,
                    "tick_size": tick_size,
                    "freeze_quantity": freeze_qty,
                    "is_expired": bool(contract.get("is_expired", False)),
                },
                "candle_provenance": contract_candle_meta.get(ik, {}),
                "cost_breakdown": costs,
                "diagnostics": {
                    "execution_model": config.execution_model,
                    "spread_assumption_disclosure": (
                        "MODELLED_SPREAD_ASSUMPTION: Historical option candles provide OHLCV+OI only; bid/ask depth is not in historical candle records."
                    ),
                    "greeks_disclosure": "MODELLED_GREEKS: Analytical Black-Scholes-Merton estimate from historical spot & option premium.",
                    "ambiguous_intrabar_collision": intrabar_collision,
                    "collision_policy": config.collision_policy,
                    "statutory_epoch": costs["epoch"],
                    "candle_source": contract_candle_meta.get(ik, {}).get("candle_source"),
                    "cache_status": contract_candle_meta.get(ik, {}).get("cache_status"),
                    "is_fixture": contract_candle_meta.get(ik, {}).get("is_fixture", False),
                },
            }
        )

    # 5. Compute Comprehensive Performance & Options-Specific Analytics
    metrics = _calculate_options_metrics(
        closed_trades,
        initial_capital=float(config.initial_capital),
        ending_capital=capital,
        max_dd_amount=max_dd_amount,
        max_dd_pct=max_dd_pct,
        skipped_count=len(skipped_signals),
        rejection_breakdown=rejection_breakdown,
    )

    earliest_u = (
        datetime.fromtimestamp(int(underlying_candles[0]["time"]), tz=timezone.utc).astimezone(IST).date().isoformat()
        if underlying_candles
        else "—"
    )
    latest_u = (
        datetime.fromtimestamp(int(underlying_candles[-1]["time"]), tz=timezone.utc).astimezone(IST).date().isoformat()
        if underlying_candles
        else "—"
    )

    # Determine Rigorous Result Classification (Section H)
    has_fixture = contracts_override is not None or any(m.get("is_fixture", False) for m in contract_candle_meta.values())
    if has_fixture or contract_source == "test_fixture":
        result_classification = "DEMO_FIXTURE_BACKTEST"
    elif contract_source in ("postgresql_cache", "local_cache") or (
        contract_candle_meta and all(m.get("cache_status") == "CACHE_HIT" for m in contract_candle_meta.values())
    ):
        result_classification = "CACHED_UPSTOX_HISTORICAL_BACKTEST"
    elif any(m.get("is_modelled", False) for m in contract_candle_meta.values()):
        result_classification = "MODELLED_DATA_BACKTEST"
    else:
        result_classification = "REAL_UPSTOX_HISTORICAL_BACKTEST"

    data_quality = {
        "data_source_classification": result_classification,
        "cost_model_version": COST_MODEL_VERSION,
        "is_fixture": has_fixture,
        "underlying_key": config.underlying_key,
        "underlying_candles_count": len(underlying_candles),
        "underlying_candle_count": len(underlying_candles),
        "underlying_earliest_date": earliest_u if underlying_candles else None,
        "underlying_latest_date": latest_u if underlying_candles else None,
        "underlying_date_range": f"{earliest_u} → {latest_u}",
        "contracts_in_universe": len(available_contracts),
        "distinct_contracts_traded": len(contracts_used),
        "contracts_resolved_count": len(contracts_used),
        "option_candles_evaluated": total_option_candles_evaluated,
        "option_candles_loaded_count": sum(len(v) for v in loaded_option_candles.values()),
        "contract_source": contract_source,
        "upstox_plus_entitlement_required": upstox_plus_required,
        "upstox_plus_required": upstox_plus_required,
        "upstox_plus_status": "UPSTOX_PLUS_ENTITLEMENT_REQUIRED" if upstox_plus_required else "UPSTOX_ENTITLED",
        "historical_bid_ask_available": False,
        "historical_provider_greeks_available": False,
        "greeks_attribution_mode": "MODELLED_GREEKS",
        "greeks_disclosure": "MODELLED_GREEKS: Historical option candles do not include provider Greeks; Delta, Gamma, Theta, Vega, and IV are analytically estimated via Black-Scholes-Merton from spot & option premium.",
        "spread_attribution_mode": f"SIMULATION_ASSUMPTION ({config.execution_model})",
        "spread_disclosure": f"SIMULATION_ASSUMPTION ({config.execution_model}): Historical option candle records contain OHLCV+OI only (no historical bid/ask quotes).",
        "ambiguous_intrabar_collisions": ambiguous_collision_count,
        "ambiguous_intrabar_episodes": ambiguous_collision_count,
        "rejection_breakdown": rejection_breakdown,
        "contract_candle_meta": contract_candle_meta,
    }

    run_id = f"OPTRUN_{uuid4().hex[:12].upper()}"
    cfg_dict = config.model_dump(mode="json")
    if "strategy_parameters" not in cfg_dict or not cfg_dict["strategy_parameters"]:
        cfg_dict["strategy_parameters"] = config.parameters_override or {}
    config_hash = _compute_fingerprint(cfg_dict)
    data_hash = _compute_fingerprint(
        {
            "u_cnt": len(underlying_candles),
            "c_cnt": len(available_contracts),
            "opt_keys": sorted(contracts_used),
        }
    )

    # Include option premium candles for the traded contracts so the dual synchronized chart can plot them immediately
    traded_contract_candles: dict[str, list[dict[str, Any]]] = {
        k: loaded_option_candles[k] for k in contracts_used if k in loaded_option_candles
    }

    result = {
        "id": run_id,
        "data_source_classification": result_classification,
        "cost_model_version": COST_MODEL_VERSION,
        "underlying_key": config.underlying_key,
        "underlying_symbol": config.underlying_symbol,
        "strategy_id": config.strategy_id,
        "strategy_name": strategy_name,
        "strategy_version": strategy_version,
        "signal_timeframe": config.signal_timeframe,
        "option_timeframe": config.option_timeframe,
        "start_date": config.start_date.isoformat(),
        "end_date": config.end_date.isoformat(),
        "initial_capital": float(config.initial_capital),
        "ending_capital": capital,
        "execution_model": config.execution_model,
        "cost_model_version": COST_MODEL_VERSION,
        "config_hash": config_hash,
        "data_hash": data_hash,
        "status": "COMPLETED",
        "config": cfg_dict,
        "metrics": metrics,
        "data_quality": data_quality,
        "equity_curve": equity_curve,
        "trades": closed_trades,
        "skipped_signals": skipped_signals,
        "underlying_candles": [
            c
            for c in underlying_candles
            if config.start_date
            <= datetime.fromtimestamp(int(c["time"]), tz=timezone.utc).astimezone(IST).date()
            <= config.end_date
        ],
        "option_candles_by_contract": traded_contract_candles,
        "option_candles_by_key": traded_contract_candles,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    if persist:
        save_option_backtest_run(result)

    return result


def _calculate_options_metrics(
    trades: list[dict[str, Any]],
    *,
    initial_capital: float,
    ending_capital: float,
    max_dd_amount: float,
    max_dd_pct: float,
    skipped_count: int,
    rejection_breakdown: dict[str, int],
) -> dict[str, Any]:
    total = len(trades)
    wins = [t for t in trades if t["net_pnl"] > 0]
    losses = [t for t in trades if t["net_pnl"] < 0]
    scratches = [t for t in trades if t["net_pnl"] == 0]

    gross_pnl = round(sum(t["gross_pnl"] for t in trades), 2)
    total_costs = round(sum(t["total_costs"] for t in trades), 2)
    net_pnl = round(sum(t["net_pnl"] for t in trades), 2)
    total_return_pct = round(((ending_capital - initial_capital) / max(1.0, initial_capital)) * 100.0, 2)

    gross_profit = round(sum(t["gross_pnl"] for t in trades if t["gross_pnl"] > 0), 2)
    gross_loss = round(sum(abs(t["gross_pnl"]) for t in trades if t["gross_pnl"] < 0), 2)
    net_wins = sum(t["net_pnl"] for t in wins)
    net_losses = abs(sum(t["net_pnl"] for t in losses))

    win_rate = round((len(wins) / total) * 100.0, 2) if total > 0 else 0.0
    profit_factor = round(net_wins / net_losses, 2) if net_losses > 0 else (99.0 if net_wins > 0 else 0.0)
    expectancy = round(net_pnl / total, 2) if total > 0 else 0.0
    avg_win = round(net_wins / len(wins), 2) if wins else 0.0
    avg_loss = round(net_losses / len(losses), 2) if losses else 0.0

    ce_trades = [t for t in trades if t["option_type"] == "CE"]
    pe_trades = [t for t in trades if t["option_type"] == "PE"]
    ce_wins = [t for t in ce_trades if t["net_pnl"] > 0]
    pe_wins = [t for t in pe_trades if t["net_pnl"] > 0]

    # Breakdown by year & month
    yearly_map: dict[str, dict[str, Any]] = {}
    monthly_map: dict[str, dict[str, Any]] = {}
    for t in trades:
        s_date = str(t.get("session_date") or "")
        yr = s_date[:4] if len(s_date) >= 4 else "Unknown"
        ym = s_date[:7] if len(s_date) >= 7 else "Unknown"
        for bucket_map, key in ((yearly_map, yr), (monthly_map, ym)):
            b = bucket_map.setdefault(
                key,
                {
                    "period": key,
                    "total_trades": 0,
                    "winning_trades": 0,
                    "losing_trades": 0,
                    "gross_profit": 0.0,
                    "gross_loss": 0.0,
                    "total_costs": 0.0,
                    "net_pnl": 0.0,
                },
            )
            b["total_trades"] += 1
            if t["net_pnl"] > 0:
                b["winning_trades"] += 1
            elif t["net_pnl"] < 0:
                b["losing_trades"] += 1
            if t["gross_pnl"] > 0:
                b["gross_profit"] = round(b["gross_profit"] + t["gross_pnl"], 2)
            elif t["gross_pnl"] < 0:
                b["gross_loss"] = round(b["gross_loss"] + abs(t["gross_pnl"]), 2)
            b["total_costs"] = round(b["total_costs"] + t["total_costs"], 2)
            b["net_pnl"] = round(b["net_pnl"] + t["net_pnl"], 2)

    for bucket_map in (yearly_map, monthly_map):
        for b in bucket_map.values():
            b["win_rate_pct"] = round((b["winning_trades"] / b["total_trades"]) * 100.0, 2) if b["total_trades"] else 0.0
            b["growth_pct"] = round((b["net_pnl"] / max(1.0, initial_capital)) * 100.0, 2)

    ivs = [
        float(t["entry_greeks"]["iv_pct"])
        for t in trades
        if isinstance(t.get("entry_greeks"), dict) and t["entry_greeks"].get("iv_pct") is not None
    ]
    deltas = [
        float(t["entry_greeks"]["delta"])
        for t in trades
        if isinstance(t.get("entry_greeks"), dict) and t["entry_greeks"].get("delta") is not None
    ]
    thetas = [
        float(t["entry_greeks"]["theta"])
        for t in trades
        if isinstance(t.get("entry_greeks"), dict) and t["entry_greeks"].get("theta") is not None
    ]

    returns = [float(t["return_pct"]) for t in trades]
    if len(returns) >= 2:
        mean_r = sum(returns) / len(returns)
        var_r = sum((r - mean_r) ** 2 for r in returns) / (len(returns) - 1)
        std_r = math.sqrt(var_r) if var_r > 0 else 0.0
        downside = [min(0.0, r) for r in returns]
        down_var = sum(d ** 2 for d in downside) / len(returns)
        down_std = math.sqrt(down_var) if down_var > 0 else 0.0
        sharpe = round((mean_r / std_r) * math.sqrt(len(returns)), 2) if std_r > 0 else 0.0
        sortino = round((mean_r / down_std) * math.sqrt(len(returns)), 2) if down_std > 0 else 0.0
    else:
        sharpe = 0.0
        sortino = 0.0
    calmar = round(total_return_pct / max_dd_pct, 2) if max_dd_pct > 0 else 0.0

    cost_totals = {
        "brokerage": round(sum(t["brokerage"] for t in trades), 2),
        "stt": round(sum(t["stt"] for t in trades), 2),
        "exchange_charges": round(sum(t["exchange_charges"] for t in trades), 2),
        "ipft": round(sum(t["ipft"] for t in trades), 2),
        "sebi_fees": round(sum(t["sebi_fees"] for t in trades), 2),
        "stamp_duty": round(sum(t["stamp_duty"] for t in trades), 2),
        "gst": round(sum(t["gst"] for t in trades), 2),
        "slippage_cost": round(sum(t["slippage_cost"] for t in trades), 2),
        "total_costs": total_costs,
    }

    return {
        "initial_capital": initial_capital,
        "ending_capital": ending_capital,
        "gross_pnl": gross_pnl,
        "gross_profit": gross_profit,
        "gross_loss": gross_loss,
        "total_costs": total_costs,
        "net_pnl": net_pnl,
        "total_return_pct": total_return_pct,
        "total_trades": total,
        "winning_trades": len(wins),
        "losing_trades": len(losses),
        "breakeven_trades": len(scratches),
        "win_rate_pct": win_rate,
        "loss_rate_pct": round(100.0 - win_rate, 2) if total > 0 else 0.0,
        "profit_factor": profit_factor,
        "expectancy_per_trade": expectancy,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "max_drawdown_amount": round(max_dd_amount, 2),
        "max_drawdown_inr": round(max_dd_amount, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "sharpe_ratio": sharpe,
        "sortino_ratio": sortino,
        "calmar_ratio": calmar,
        "avg_holding_bars": round(sum(t["holding_bars"] for t in trades) / total, 1) if total > 0 else 0.0,
        "avg_premium_paid": round(sum(t["entry_premium"] for t in trades) / total, 2) if total > 0 else 0.0,
        "avg_entry_premium": round(sum(t["entry_premium"] for t in trades) / total, 2) if total > 0 else 0.0,
        "avg_premium_exit": round(sum(t["exit_premium"] for t in trades) / total, 2) if total > 0 else 0.0,
        "avg_exit_premium": round(sum(t["exit_premium"] for t in trades) / total, 2) if total > 0 else 0.0,
        "avg_capital_committed": round(sum(t["committed_capital"] for t in trades) / total, 2) if total > 0 else 0.0,
        "avg_lots": round(sum(t["lots"] for t in trades) / total, 2) if total > 0 else 0.0,
        "total_option_turnover": round(
            sum((t["entry_premium"] + t["exit_premium"]) * t["quantity"] for t in trades), 2
        ),
        # Itemized statutory & execution cost totals
        "cost_totals": cost_totals,
        "total_slippage_cost": cost_totals["slippage_cost"],
        "total_brokerage": cost_totals["brokerage"],
        "total_stt": cost_totals["stt"],
        "total_exchange_charges": cost_totals["exchange_charges"],
        "total_gst": cost_totals["gst"],
        "total_stamp_duty": cost_totals["stamp_duty"],
        "total_sebi_fees": cost_totals["sebi_fees"],
        "total_ipft": cost_totals["ipft"],
        # Options-specific breakdown
        "ce_trades": len(ce_trades),
        "ce_trades_count": len(ce_trades),
        "ce_win_rate_pct": round((len(ce_wins) / len(ce_trades)) * 100.0, 2) if ce_trades else 0.0,
        "ce_net_pnl": round(sum(t["net_pnl"] for t in ce_trades), 2),
        "pe_trades": len(pe_trades),
        "pe_trades_count": len(pe_trades),
        "pe_win_rate_pct": round((len(pe_wins) / len(pe_trades)) * 100.0, 2) if pe_trades else 0.0,
        "pe_net_pnl": round(sum(t["net_pnl"] for t in pe_trades), 2),
        "atm_trades_count": sum(1 for t in trades if t.get("moneyness") == "ATM"),
        "itm_trades_count": sum(1 for t in trades if str(t.get("moneyness") or "").startswith("ITM")),
        "otm_trades_count": sum(1 for t in trades if str(t.get("moneyness") or "").startswith("OTM")),
        "weekly_expiry_trades": sum(1 for t in trades if t.get("weekly", True)),
        "monthly_expiry_trades": sum(1 for t in trades if not t.get("weekly", True)),
        "avg_dte_at_entry": round(sum(t["dte_at_entry"] for t in trades) / total, 1) if total > 0 else 0.0,
        "avg_dte_at_exit": round(sum(t["dte_at_exit"] for t in trades) / total, 1) if total > 0 else 0.0,
        "avg_modelled_iv_at_entry": round(sum(ivs) / len(ivs), 2) if ivs else None,
        "avg_modelled_delta_at_entry": round(sum(deltas) / len(deltas), 3) if deltas else None,
        "avg_modelled_theta_at_entry": round(sum(thetas) / len(thetas), 2) if thetas else None,
        "greeks_attribution_source": "MODELLED_GREEKS",
        "skipped_signals_count": skipped_count,
        "skipped_signal_count": skipped_count,
        "rejection_breakdown": rejection_breakdown,
        "yearly_breakdown": [yearly_map[k] for k in sorted(yearly_map.keys())],
        "annual_breakdown": [yearly_map[k] for k in sorted(yearly_map.keys())],
        "monthly_breakdown": [monthly_map[k] for k in sorted(monthly_map.keys())],
    }
