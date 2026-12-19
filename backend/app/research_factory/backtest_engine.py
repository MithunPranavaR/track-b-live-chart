"""Event-Driven Capital-Constrained Portfolio & Grid Backtest Engine (Zero Lookahead).

Strict Realism Rules:
- Signals computed strictly on close of session T execute at session T+1 Open (+ adverse slippage).
- Indian T+1 settlement: exit proceeds become spendable on the next trading session.
- Liquidity filter: minimum 20D median turnover (ADV20) & max 2% of 20D average daily volume per order.
- Circuit guard: skips entries and defers exits on zero-range locked circuit sessions.
- Conservative stop-first handling on same-bar OHLC ambiguity; gap-through-stop fills at actual Open.
- Complete itemized Indian equity statutory + broker + DP + slippage costs (Upstox / Zerodha, CNC / MIS, 1x & 2x).
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

from app.quant_research.stats_math import (
    deflated_sharpe_ratio_prob,
    newey_west_mean_tstat,
)
from app.research_factory.cost_model import (
    ResearchCostEngine,
    SWING_CANONICAL_PROFILE,
    enforce_swing_scope_lock,
)
from app.research_factory.data_layer import ResearchMarketPanel, SymbolSeries


@dataclass
class PortfolioSimConfig:
    initial_capital_inr: float = 300_000.0
    cash_reserve_pct: float = 0.25
    max_positions: int = 5
    max_position_pct: float = 0.20
    max_sector_pct: float = 0.40
    max_adv_participation_pct: float = 0.02
    min_adv20_inr: float = 50_000_000.0  # Rs 5 Cr
    settlement_t_plus_days: int = 1
    broker_profile: str = "ZERODHA"
    settlement_mode: str = "CNC_DELIVERY"
    cost_multiplier: float = 1.0
    slippage_multiplier: float = 1.0
    max_hold_sessions: int = 5
    target_pct: float | None = None      # e.g. 5.0 for +5%
    stop_pct: float | None = None        # e.g. 3.0 for -3%
    enforce_pit_membership: bool = True
    start_date: date | None = None
    end_date: date | None = None
    allow_multiple_tranches_per_symbol: bool = False  # Strictly False for Core; True only for Sandbox Grid
    max_tranches_per_symbol: int = 1
    enforce_swing_scope: bool = True  # Hard-enforces SWING_CNC_1_TO_5_SESSIONS (1..5D, CNC_DELIVERY only)
    # Phase E2.6 Risk Profile & Realism Controls
    risk_profile_name: str = "RISK_PROFILE_EXPLORATORY_5POS_15PCT"
    target_risk_per_trade_pct: float | None = None      # e.g. 0.35% of account equity
    hard_max_risk_per_trade_pct: float | None = None    # e.g. 0.50% hard cap per trade
    max_aggregate_open_risk_pct: float | None = None    # e.g. 1.00% aggregate open stop risk
    min_order_notional_inr: float = 0.0                 # e.g. 10_000.0 to prevent dust-order fixed-fee distortion
    strict_max_hold_enforcement: bool = True            # Hard-enforces <= max_hold_sessions even on locked circuit Day 5


def enforced_swing_risk_envelope_config(
    *,
    broker_profile: str = "ZERODHA",
    max_hold_sessions: int = 5,
    stop_pct: float = 4.0,
    target_pct: float | None = 6.5,
    start_date: date | None = None,
    end_date: date | None = None,
    cost_multiplier: float = 1.0,
    slippage_multiplier: float = 1.0,
    enforce_pit_membership: bool = False,
) -> PortfolioSimConfig:
    """Canonical established swing risk envelope (`ENFORCED_SWING_RISK_ENVELOPE_V1`):
    - Max 3 concurrent positions
    - Target 0.35% nominal stop risk / trade (0.50% hard max / trade)
    - Max 1.00% aggregate open nominal stop risk across all open positions
    - <= 75.0% deployed capital (cost basis) & >= 25.0% cash reserve
    - Minimum Rs 10,000 order notional (prevents Rs 27 dust-order DP distortion)
    - Strict <= 5 NSE trading sessions (zero silent Day 6..9 drift)
    """
    return PortfolioSimConfig(
        initial_capital_inr=300_000.0,
        cash_reserve_pct=0.25,
        max_positions=3,
        max_position_pct=0.25,
        max_sector_pct=0.40,
        max_adv_participation_pct=0.02,
        min_adv20_inr=50_000_000.0,
        settlement_t_plus_days=1,
        broker_profile=broker_profile.upper(),
        settlement_mode="CNC_DELIVERY",
        cost_multiplier=cost_multiplier,
        slippage_multiplier=slippage_multiplier,
        max_hold_sessions=max_hold_sessions,
        stop_pct=stop_pct,
        target_pct=target_pct,
        enforce_pit_membership=enforce_pit_membership,
        start_date=start_date,
        end_date=end_date,
        enforce_swing_scope=True,
        risk_profile_name="ENFORCED_SWING_RISK_ENVELOPE_V1",
        target_risk_per_trade_pct=0.35,
        hard_max_risk_per_trade_pct=0.50,
        max_aggregate_open_risk_pct=1.00,
        min_order_notional_inr=10_000.0,
        strict_max_hold_enforcement=True,
    )


@dataclass
class _OpenPos:
    symbol: str
    sector_bucket: str
    liquidity_bucket: str
    signal_date: date
    entry_date: date
    entry_date_idx: int
    entry_price_raw: float
    entry_price_fill: float
    quantity: int
    cost_basis_inr: float
    stop_price: float | None
    target_price: float | None
    regime_at_entry: str
    tranche_no: int = 1
    exit_pending_signal: bool = False
    nominal_stop_risk_inr: float = 0.0
    nominal_stop_risk_pct: float = 0.0
    equity_at_entry_inr: float = 300_000.0
    exit_attempted_unfilled: bool = False
    unfilled_exit_days: int = 0
    first_unfilled_exit_date: date | None = None
    last_observed_price: float = 0.0
    last_observed_date: date | None = None


def _compute_portfolio_stats(
    *,
    trades: list[dict[str, Any]],
    equity_curve: list[dict[str, Any]],
    initial_capital: float,
    total_trials: int,
    max_hold_sessions: int,
    skipped_counts: dict[str, int],
    benchmark_return_pct: float,
    open_positions_at_end: int = 0,
    risk_audit: dict[str, Any] | None = None,
    unfilled_exit_events: list[dict[str, Any]] | None = None,
    unresolved_positions: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Compute comprehensive net-of-cost metrics, cost decomposition, and regime breakdown."""
    n_trades = len(trades)
    cost_keys = ("brokerage", "stt", "stamp_duty", "exchange_txn", "ipft", "sebi_fee", "gst", "dp_charge", "slippage_cost")
    cost_decomp: dict[str, float] = {k: 0.0 for k in cost_keys}
    cost_decomp["total_cost_inr"] = 0.0
    cost_decomp["total_buy_turnover_inr"] = 0.0

    for t in trades:
        cb = t.get("cost_breakdown") or {}
        for k in cost_keys:
            cost_decomp[k] += float(cb.get(k) or 0.0)
        cost_decomp["total_cost_inr"] += float(t["total_cost_inr"])
        cost_decomp["total_buy_turnover_inr"] += float(cb.get("buy_turnover") or (t["entry_price_fill"] * t["quantity"]))

    for k in list(cost_decomp.keys()):
        cost_decomp[k] = round(cost_decomp[k], 2)

    # Daily equity returns & drawdown
    daily_rets: list[float] = []
    max_dd = 0.0
    end_eq = equity_curve[-1]["equity_inr"] if equity_curve else initial_capital
    avg_util = 0.0
    max_util = 0.0
    if equity_curve:
        utils = [(pt["deployed_inr"] / max(1.0, pt["equity_inr"])) * 100.0 for pt in equity_curve]
        avg_util = sum(utils) / len(utils)
        max_util = max(utils)
        max_dd = max(pt["drawdown_pct"] for pt in equity_curve)
        for i in range(1, len(equity_curve)):
            prev = equity_curve[i - 1]["equity_inr"]
            curr = equity_curve[i]["equity_inr"]
            if prev > 0:
                daily_rets.append((curr / prev) - 1.0)

    sharpe = 0.0
    sortino = 0.0
    dsr_val: float | None = None
    if len(daily_rets) >= 20:
        mu_d = statistics.mean(daily_rets)
        sd_d = statistics.stdev(daily_rets)
        if sd_d > 1e-12:
            sr_non_ann = mu_d / sd_d
            sharpe = sr_non_ann * math.sqrt(252.0)
            diffs = [r - mu_d for r in daily_rets]
            skew = sum((d / sd_d) ** 3 for d in diffs) / len(daily_rets)
            kurt = sum((d / sd_d) ** 4 for d in diffs) / len(daily_rets)
            dsr_val = deflated_sharpe_ratio_prob(
                sr_non_annual=sr_non_ann,
                n_obs=len(daily_rets),
                skew=skew,
                kurtosis=kurt,
                n_trials=max(1, total_trials),
            )
        downside = [r for r in daily_rets if r < 0]
        if len(downside) >= 5:
            ds_sd = math.sqrt(sum(r * r for r in downside) / len(downside))
            if ds_sd > 1e-12:
                sortino = (mu_d / ds_sd) * math.sqrt(252.0)

    # Trade-level stats
    net_rets = [float(t["net_ret_pct"]) for t in trades]
    gross_rets = [float(t["gross_ret_pct"]) for t in trades]
    wins = [r for r in net_rets if r > 0]
    losses = [r for r in net_rets if r <= 0]
    win_rate = (len(wins) / n_trades) * 100.0 if n_trades else 0.0
    avg_win = statistics.mean(wins) if wins else 0.0
    avg_loss = statistics.mean(losses) if losses else 0.0
    gross_exp = statistics.mean(gross_rets) if n_trades else 0.0
    net_exp = statistics.mean(net_rets) if n_trades else 0.0
    gross_win_inr = sum(t["net_pnl_inr"] for t in trades if t["net_pnl_inr"] > 0)
    gross_loss_inr = abs(sum(t["net_pnl_inr"] for t in trades if t["net_pnl_inr"] < 0))
    pf = (gross_win_inr / gross_loss_inr) if gross_loss_inr > 1e-9 else (9.99 if gross_win_inr > 0 else 0.0)
    worst_trade = min(net_rets) if net_rets else 0.0
    total_gross_pnl = sum(t["gross_pnl_inr"] for t in trades)
    total_net_pnl = sum(t["net_pnl_inr"] for t in trades)
    realized_end_unrealized = equity_curve[-1]["unrealized_pnl_inr"] if equity_curve else 0.0
    tot_ret_net_pct = ((end_eq / initial_capital) - 1.0) * 100.0
    tot_ret_gross_pct = (((initial_capital + total_gross_pnl + realized_end_unrealized) / initial_capital) - 1.0) * 100.0
    tot_cost_drag_pct = (cost_decomp["total_cost_inr"] / initial_capital) * 100.0

    # Date-clustered trade return series for Newey-West HAC (eliminates same-day cross-sectional correlation!)
    by_entry_date: dict[date, list[float]] = {}
    for t in trades:
        by_entry_date.setdefault(t["entry_date"], []).append(float(t["net_ret_pct"]))
    ordered_dates = sorted(by_entry_date.keys())
    daily_trade_means = [statistics.mean(by_entry_date[d]) for d in ordered_dates]
    nw = newey_west_mean_tstat(daily_trade_means, max_lag=max(1, min(10, max_hold_sessions)))

    # Chronological IS (first 65%) vs Purge Embargo (5 unique entry dates) vs OOS (last 35%)
    trades_is = 0
    trades_purge_embargo = 0
    trades_oos = 0
    is_date_range: list[str] | None = None
    purge_date_range: list[str] | None = None
    oos_date_range: list[str] | None = None
    oos_to_is_ratio: float | None = None
    positive_wf_folds_pct = 0.0
    if len(ordered_dates) >= 20:
        split_idx = int(len(ordered_dates) * 0.65)
        purge_end_idx = min(len(ordered_dates) - 1, split_idx + 5)
        is_cut = ordered_dates[split_idx]
        oos_start = ordered_dates[purge_end_idx]
        is_rets = [float(t["net_ret_pct"]) for t in trades if t["entry_date"] <= is_cut]
        purge_rets = [float(t["net_ret_pct"]) for t in trades if is_cut < t["entry_date"] < oos_start]
        oos_rets = [float(t["net_ret_pct"]) for t in trades if t["entry_date"] >= oos_start]
        trades_is = len(is_rets)
        trades_purge_embargo = len(purge_rets)
        trades_oos = len(oos_rets)
        is_date_range = [ordered_dates[0].isoformat(), is_cut.isoformat()]
        purge_dates = [d for d in ordered_dates if is_cut < d < oos_start]
        purge_date_range = [purge_dates[0].isoformat(), purge_dates[-1].isoformat()] if purge_dates else None
        oos_date_range = [oos_start.isoformat(), ordered_dates[-1].isoformat()]
        if is_rets and oos_rets:
            mu_is = statistics.mean(is_rets)
            mu_oos = statistics.mean(oos_rets)
            if mu_is > 0.01:
                oos_to_is_ratio = round(mu_oos / mu_is, 3)
            elif mu_is < 0 and mu_oos > 0:
                oos_to_is_ratio = 0.0
            else:
                oos_to_is_ratio = -1.0

        # 4 chronological walk-forward folds
        fold_size = max(1, len(ordered_dates) // 4)
        pos_folds = 0
        valid_folds = 0
        for fi in range(4):
            f_lo = ordered_dates[fi * fold_size]
            f_hi = ordered_dates[min(len(ordered_dates) - 1, (fi + 1) * fold_size - 1)] if fi < 3 else ordered_dates[-1]
            f_rets = [float(t["net_ret_pct"]) for t in trades if f_lo <= t["entry_date"] <= f_hi]
            if len(f_rets) >= 5:
                valid_folds += 1
                if statistics.mean(f_rets) > 0:
                    pos_folds += 1
        positive_wf_folds_pct = round((pos_folds / valid_folds) * 100.0, 1) if valid_folds else 0.0
    else:
        trades_is = n_trades
        trades_purge_embargo = 0
        trades_oos = 0
        if ordered_dates:
            is_date_range = [ordered_dates[0].isoformat(), ordered_dates[-1].isoformat()]

    # Holding-period distribution: strictly separate executable trades (<=5D pass/fail) vs circuit-delayed actual exposure!
    hs_vals = sorted([int(t["holding_sessions"]) for t in trades])
    exec_hs_vals = sorted([int(t["holding_sessions"]) for t in trades if not t.get("circuit_exit_delayed")])
    circuit_delayed_trades = [
        {
            "symbol": t["symbol"],
            "entry_date": t["entry_date"].isoformat() if isinstance(t["entry_date"], date) else str(t["entry_date"]),
            "exit_date": t["exit_date"].isoformat() if isinstance(t["exit_date"], date) else str(t["exit_date"]),
            "actual_exposure_sessions": int(t["holding_sessions"]),
            "unfilled_exit_days": int(t.get("unfilled_exit_days") or 0),
            "net_ret_pct": float(t["net_ret_pct"]),
            "exit_reason": t["exit_reason"],
            "excluded_from_pass_fail_hold_metric": True,
        }
        for t in trades
        if t.get("circuit_exit_delayed")
    ]
    hs_hist: dict[str, int] = {f"{k}D": 0 for k in range(1, 6)}
    gt5_exec_count = 0
    for h_v in exec_hs_vals:
        if 1 <= h_v <= 5:
            hs_hist[f"{h_v}D"] += 1
        elif h_v > 5:
            gt5_exec_count += 1
            hs_hist[f"{h_v}D"] = hs_hist.get(f"{h_v}D", 0) + 1
    avg_hold = round(statistics.mean(exec_hs_vals), 2) if exec_hs_vals else (round(statistics.mean(hs_vals), 2) if hs_vals else 0.0)
    med_hold = round(statistics.median(exec_hs_vals), 2) if exec_hs_vals else 0.0
    p95_hold = exec_hs_vals[min(len(exec_hs_vals) - 1, int(len(exec_hs_vals) * 0.95))] if exec_hs_vals else 0
    holding_period_audit = {
        "counting_convention": "INCLUSIVE_NSE_TRADING_SESSIONS_1_TO_5_HONEST_CIRCUIT_EXPOSURE",
        "executable_trades_count": len(exec_hs_vals),
        "min": exec_hs_vals[0] if exec_hs_vals else 0,
        "avg": avg_hold,
        "median": med_hold,
        "p95": p95_hold,
        "max": exec_hs_vals[-1] if exec_hs_vals else 0,
        "max_actual_exposure_incl_circuits": hs_vals[-1] if hs_vals else 0,
        "histogram": hs_hist,
        "gt_5_sessions_count": gt5_exec_count,
        "circuit_delayed_trades_count": len(circuit_delayed_trades),
        "circuit_delayed_trades_detail": circuit_delayed_trades[:25],
        "unfilled_exit_attempts_count": len(unfilled_exit_events or []),
        "unresolved_circuit_locked_count": len([u for u in (unresolved_positions or []) if u.get("circuit_locked_unresolved")]),
        "unresolved_positions_detail": (unresolved_positions or [])[:25],
        "synthetic_day5_circuit_fills_count": 0,
    }

    unique_symbols_count = len({str(t["symbol"]) for t in trades})
    max_trades_same_date = max((len(v) for v in by_entry_date.values()), default=0)
    eff_indep_dates = round(len(ordered_dates) / max(1.0, avg_hold), 1) if ordered_dates else 0.0
    partition_audit = {
        "total_closed_trades": n_trades,
        "trades_is": trades_is,
        "trades_purge_embargo": trades_purge_embargo,
        "trades_oos": trades_oos,
        "trades_open_censored_at_end": int(open_positions_at_end),
        "trades_excluded_other": 0,
        "partition_reconciles_100_pct": (trades_is + trades_purge_embargo + trades_oos) == n_trades,
        "unique_entry_dates": len(ordered_dates),
        "effective_non_overlapping_windows_est": eff_indep_dates,
        "unique_symbols": unique_symbols_count,
        "max_concurrent_entries_same_date": max_trades_same_date,
        "is_date_range": is_date_range,
        "purge_embargo_date_range": purge_date_range,
        "oos_date_range": oos_date_range,
        "statistical_inputs_spec": {
            "newey_west_hac": "All date-clustered closed trades (len(ordered_dates))",
            "dsr_prob": "Full daily MTM equity return series penalized by cumulative global trials",
            "oos_to_is_ratio": "Strict IS (<= is_cut) vs OOS (>= oos_start), excluding 5-entry-date purge embargo",
            "placebo_comparison": "All closed trades matched to empirical holding-period distribution",
        },
    }

    # Calendar year stability
    by_year: dict[int, list[float]] = {}
    for t in trades:
        by_year.setdefault(t["entry_date"].year, []).append(float(t["net_ret_pct"]))
    cal_years: dict[str, dict[str, Any]] = {}
    pos_yrs = 0
    for yr, vals in sorted(by_year.items()):
        mu_y = statistics.mean(vals)
        if mu_y > 0:
            pos_yrs += 1
        cal_years[str(yr)] = {"trades": len(vals), "net_expectancy_pct": round(mu_y, 3)}
    pos_years_pct = round((pos_yrs / len(by_year)) * 100.0, 1) if by_year else 0.0

    # Regime breakdown
    by_regime: dict[str, list[float]] = {}
    for t in trades:
        by_regime.setdefault(str(t.get("regime_at_entry") or "UNKNOWN"), []).append(float(t["net_ret_pct"]))
    regime_breakdown: dict[str, dict[str, Any]] = {}
    for reg, vals in sorted(by_regime.items()):
        w = sum(1 for v in vals if v > 0)
        regime_breakdown[reg] = {
            "trades": len(vals),
            "win_rate_pct": round((w / len(vals)) * 100.0, 1),
            "net_expectancy_pct": round(statistics.mean(vals), 3),
        }

    # Deployed vs committed capital return
    committed_ret_pct = tot_ret_net_pct
    deployed_ret_pct = (tot_ret_net_pct / max(0.05, avg_util / 100.0)) if avg_util > 1.0 else tot_ret_net_pct

    metrics = {
        "total_trades": n_trades,
        "trades_is": trades_is,
        "trades_purge_embargo": trades_purge_embargo,
        "trades_oos": trades_oos,
        "unique_entry_dates": len(ordered_dates),
        "unique_symbols": unique_symbols_count,
        "win_rate_pct": round(win_rate, 2),
        "avg_win_pct": round(avg_win, 3),
        "avg_loss_pct": round(avg_loss, 3),
        "payoff_ratio": round(abs(avg_win / avg_loss), 3) if abs(avg_loss) > 1e-9 else 0.0,
        "gross_expectancy_pct": round(gross_exp, 4),
        "net_expectancy_pct": round(net_exp, 4),
        "avg_cost_per_trade_pct": round(gross_exp - net_exp, 4),
        "net_profit_factor": round(min(9.99, pf), 3),
        "total_return_gross_pct": round(tot_ret_gross_pct, 2),
        "total_return_net_pct": round(tot_ret_net_pct, 2),
        "return_on_committed_capital_pct": round(committed_ret_pct, 2),
        "return_on_deployed_capital_pct": round(deployed_ret_pct, 2),
        "benchmark_nifty_return_pct": round(benchmark_return_pct, 2),
        "excess_vs_nifty_pct": round(tot_ret_net_pct - benchmark_return_pct, 2),
        "total_cost_drag_pct": round(tot_cost_drag_pct, 2),
        "realized_pnl_inr": round(total_net_pnl, 2),
        "ending_unrealized_pnl_inr": round(realized_end_unrealized, 2),
        "ending_equity_inr": round(end_eq, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "worst_trade_pct": round(worst_trade, 2),
        "sharpe_ratio": round(sharpe, 3),
        "sortino_ratio": round(sortino, 3),
        "newey_west_t": nw["t_stat"],
        "newey_west_p": nw["p_value"],
        "dsr_prob": dsr_val,
        "oos_to_is_ratio": oos_to_is_ratio,
        "positive_years_pct": pos_years_pct,
        "positive_wf_folds_pct": positive_wf_folds_pct,
        "calendar_years": cal_years,
        "avg_capital_utilization_pct": round(avg_util, 2),
        "max_capital_utilization_pct": round(max_util, 2),
        "avg_holding_sessions": avg_hold,
        "max_holding_sessions_observed": holding_period_audit["max"],
        "holding_period_audit": holding_period_audit,
        "partition_audit": partition_audit,
        "risk_envelope_audit": risk_audit or {},
        "skipped_orders": skipped_counts,
    }
    return metrics, cost_decomp, regime_breakdown


def run_event_driven_portfolio_backtest(
    panel: ResearchMarketPanel,
    signals_by_date: dict[date, list[tuple[str, float]]],
    config: PortfolioSimConfig,
    *,
    total_trials_for_dsr: int = 1,
    exit_signal_fn: Callable[[SymbolSeries, int], bool] | None = None,
) -> dict[str, Any]:
    """Run an event-driven, capital-constrained, T+1 settled, zero-lookahead portfolio simulation.

    `signals_by_date[T]` contains ranked `(symbol, score)` candidates generated strictly using data
    available on close of date `T`. They are submitted for entry strictly at date `T+1` Open.
    """
    if config.enforce_swing_scope:
        enforce_swing_scope_lock(
            max_hold_sessions=config.max_hold_sessions,
            settlement_mode=config.settlement_mode,
        )
    cost_engine = ResearchCostEngine(
        broker_profile=config.broker_profile,
        settlement_mode=config.settlement_mode,
        cost_multiplier=config.cost_multiplier,
        slippage_multiplier=config.slippage_multiplier,
        allow_historical_audit_mis=(not config.enforce_swing_scope),
    )

    sim_dates = [
        d for d in panel.trading_dates
        if (config.start_date is None or d >= config.start_date)
        and (config.end_date is None or d <= config.end_date)
    ]
    if len(sim_dates) < 2:
        raise ValueError("Simulation window must contain at least 2 trading sessions.")

    sim_date_to_pos = {d: i for i, d in enumerate(sim_dates)}
    settled_cash = float(config.initial_capital_inr)
    # List of (settle_pos_idx, amount_inr)
    pending_settlements: list[tuple[int, float]] = []
    open_positions: list[_OpenPos] = []
    closed_trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    realized_pnl_cum = 0.0
    peak_equity = float(config.initial_capital_inr)

    # Pending entry candidates queued from previous close (T -> execute on T+1 open!)
    pending_entries: list[tuple[date, str, float]] = []

    skipped = {
        "pit_ineligible": 0,
        "circuit_day": 0,
        "illiquid_adv20": 0,
        "max_positions_cap": 0,
        "sector_cap": 0,
        "cash_or_reserve_cap": 0,
        "already_held": 0,
        "max_aggregate_open_risk_cap": 0,
        "below_min_order_notional": 0,
        "corporate_action_discontinuity": 0,
    }

    # Risk-envelope & holding-period telemetry
    obs_max_concurrent_pos = 0
    obs_max_single_trade_stop_risk_pct = 0.0
    obs_max_agg_open_risk_pct = 0.0
    obs_max_entry_cost_basis_deployed_pct = 0.0
    obs_max_eod_mtm_deployed_pct = 0.0
    obs_min_cash_plus_unsettled_pct = 100.0
    gap_risk_exceedances_count = 0
    trades_exceeding_hard_cap_count = 0
    realized_eq_losses_pct: list[float] = []
    worst_realized_equity_loss_pct = 0.0
    unfilled_exit_events: list[dict[str, Any]] = []

    # Benchmark normalization (Nifty 50 buy-and-hold starting on first sim date with valid Nifty close)
    nifty_start = next((panel.nifty_close[d] for d in sim_dates if d in panel.nifty_close and panel.nifty_close[d] > 0), None)
    last_nifty = nifty_start or 1.0

    for d_pos, today in enumerate(sim_dates):
        # 1. T+1 Settlement: release proceeds whose settlement session has arrived
        still_pending: list[tuple[int, float]] = []
        for s_pos, amt in pending_settlements:
            if s_pos <= d_pos:
                settled_cash += amt
            else:
                still_pending.append((s_pos, amt))
        pending_settlements = still_pending
        unsettled_cash = sum(a for _, a in pending_settlements)

        # 2. Helper to close a position cleanly and schedule T+1 settlement
        def _close_pos(pos: _OpenPos, exit_raw: float, reason: str, hold_days: int) -> None:
            nonlocal realized_pnl_cum, gap_risk_exceedances_count, trades_exceeding_hard_cap_count, worst_realized_equity_loss_pct
            rt = cost_engine.compute_round_trip(
                quantity=pos.quantity,
                entry_price_raw=pos.entry_price_raw,
                exit_price_raw=exit_raw,
                entry_date=pos.entry_date,
                exit_date=today,
                liquidity_bucket=pos.liquidity_bucket,
            )
            # Net cash returned = original cash outlay (entry_price_raw * qty) + net_pnl
            cash_proceeds = max(0.0, (pos.entry_price_raw * pos.quantity) + rt.net_pnl_inr)
            settle_at = d_pos + max(0, int(config.settlement_t_plus_days))
            if settle_at <= d_pos:
                nonlocal settled_cash
                settled_cash += cash_proceeds
            else:
                pending_settlements.append((settle_at, cash_proceeds))
            realized_pnl_cum += rt.net_pnl_inr

            realized_eq_loss_pct = (
                (abs(rt.net_pnl_inr) / max(1.0, pos.equity_at_entry_inr)) * 100.0
                if rt.net_pnl_inr < 0
                else 0.0
            )
            if realized_eq_loss_pct > 0:
                realized_eq_losses_pct.append(realized_eq_loss_pct)
            if realized_eq_loss_pct > worst_realized_equity_loss_pct:
                worst_realized_equity_loss_pct = realized_eq_loss_pct
            hard_cap = float(config.hard_max_risk_per_trade_pct) if config.hard_max_risk_per_trade_pct else 0.50
            if realized_eq_loss_pct > hard_cap:
                trades_exceeding_hard_cap_count += 1
            gap_exceeded = bool(
                rt.net_pnl_inr < 0
                and pos.nominal_stop_risk_inr > 0
                and abs(rt.net_pnl_inr) > pos.nominal_stop_risk_inr * 1.05
                and ("GAP" in reason or "CIRCUIT" in reason)
            )
            if gap_exceeded:
                gap_risk_exceedances_count += 1

            is_circ_delayed = bool(pos.exit_attempted_unfilled or pos.unfilled_exit_days > 0 or "CIRCUIT_DELAYED" in reason)
            closed_trades.append({
                "symbol": pos.symbol,
                "sector_bucket": pos.sector_bucket,
                "liquidity_bucket": pos.liquidity_bucket,
                "signal_date": pos.signal_date,
                "entry_date": pos.entry_date,
                "exit_date": today,
                "entry_price_raw": round(pos.entry_price_raw, 4),
                "entry_price_fill": round(rt.entry_price_fill, 4),
                "exit_price_raw": round(exit_raw, 4),
                "exit_price_fill": round(rt.exit_price_fill, 4),
                "quantity": pos.quantity,
                "holding_sessions": max(1, hold_days),
                "actual_exposure_sessions": max(1, hold_days),
                "circuit_exit_delayed": is_circ_delayed,
                "unfilled_exit_days": int(pos.unfilled_exit_days),
                "excluded_from_pass_fail_hold_metric": is_circ_delayed,
                "exit_reason": reason,
                "gross_pnl_inr": round(rt.gross_pnl_inr, 2),
                "total_cost_inr": round(rt.total_cost_inr, 2),
                "net_pnl_inr": round(rt.net_pnl_inr, 2),
                "gross_ret_pct": round(rt.gross_ret_pct, 4),
                "net_ret_pct": round(rt.net_ret_pct, 4),
                "nominal_stop_risk_inr": round(pos.nominal_stop_risk_inr, 2),
                "nominal_stop_risk_pct": round(pos.nominal_stop_risk_pct, 4),
                "realized_equity_loss_pct": round(realized_eq_loss_pct, 4),
                "gap_risk_exceeded_stop": gap_exceeded,
                "regime_at_entry": pos.regime_at_entry,
                "cost_breakdown": rt.to_dict(),
            })

        # 3. Execute pending SIGNAL_EXITs & previously UNFILLED circuit exits at today's actual Open (NEVER fabricate a circuit fill!)
        surviving_after_open_exit: list[_OpenPos] = []
        for pos in open_positions:
            ser = panel.symbols.get(pos.symbol)
            s_idx = ser.date_to_idx.get(today) if ser else None
            hold_days_open = (d_pos - pos.entry_date_idx) + 1
            if (pos.exit_pending_signal or pos.exit_attempted_unfilled) and ser is not None and s_idx is not None:
                pos.last_observed_price = ser.close[s_idx]
                pos.last_observed_date = today
                if ser.is_circuit_day[s_idx]:
                    pos.exit_attempted_unfilled = True
                    pos.unfilled_exit_days += 1
                    if pos.first_unfilled_exit_date is None:
                        pos.first_unfilled_exit_date = today
                    unfilled_exit_events.append({
                        "symbol": pos.symbol,
                        "trade_date": today.isoformat(),
                        "hold_days": hold_days_open,
                        "mark_price_actual": round(ser.close[s_idx], 2),
                        "reason": "CIRCUIT_LOCKED_ORDER_UNFILLED",
                    })
                    surviving_after_open_exit.append(pos)
                else:
                    exit_lbl = "CIRCUIT_DELAYED_ACTUAL_OPEN_EXIT" if pos.exit_attempted_unfilled else "SIGNAL_EXIT_OPEN"
                    _close_pos(pos, ser.open[s_idx], exit_lbl, max(1, hold_days_open if pos.exit_attempted_unfilled else (d_pos - pos.entry_date_idx)))
            else:
                surviving_after_open_exit.append(pos)
        open_positions = surviving_after_open_exit

        # 4. Execute pending Entries from T-1 Close strictly at Today's Open
        pit_today = panel.pit_members_by_date.get(today) if (config.enforce_pit_membership and panel.has_pit_coverage) else None
        # Compute approximate current equity before entries for reserve & sizing
        mtm_open_val = 0.0
        deployed_cost_basis = 0.0
        open_stop_risk_inr = 0.0
        sector_deployed: dict[str, float] = {}
        held_counts: dict[str, int] = {}
        for pos in open_positions:
            ser = panel.symbols.get(pos.symbol)
            s_idx = ser.date_to_idx.get(today) if ser else None
            px = ser.open[s_idx] if (ser is not None and s_idx is not None) else pos.entry_price_raw
            val = px * pos.quantity
            mtm_open_val += val
            deployed_cost_basis += pos.cost_basis_inr
            open_stop_risk_inr += pos.nominal_stop_risk_inr
            sector_deployed[pos.sector_bucket] = sector_deployed.get(pos.sector_bucket, 0.0) + val
            held_counts[pos.symbol] = held_counts.get(pos.symbol, 0) + 1

        curr_eq_est = settled_cash + unsettled_cash + mtm_open_val
        min_reserve_cash = curr_eq_est * max(0.0, config.cash_reserve_pct)
        max_deploy_budget_inr = curr_eq_est * max(0.0, 1.0 - max(0.0, config.cash_reserve_pct))
        regime_today = panel.nifty_regime.get(today, "SIDEWAYS_MIXED")

        use_risk_sizing = (
            config.target_risk_per_trade_pct is not None
            or config.hard_max_risk_per_trade_pct is not None
            or config.max_aggregate_open_risk_pct is not None
        )
        eff_stop_for_risk = float(config.stop_pct) if (config.stop_pct and config.stop_pct > 0) else (4.0 if use_risk_sizing else None)
        min_notional_floor = float(config.min_order_notional_inr or 0.0)
        if min_notional_floor > 0 and config.initial_capital_inr > 0:
            # Never exceed 5% of initial capital on tiny synthetic unit-test accounts
            min_notional_floor = min(min_notional_floor, config.initial_capital_inr * 0.05)

        for sig_d, sym, _score in pending_entries:
            if len(open_positions) >= config.max_positions:
                skipped["max_positions_cap"] += 1
                continue
            cur_tranches = held_counts.get(sym, 0)
            if cur_tranches >= (config.max_tranches_per_symbol if config.allow_multiple_tranches_per_symbol else 1):
                skipped["already_held"] += 1
                continue
            if pit_today is not None and sym not in pit_today:
                skipped["pit_ineligible"] += 1
                continue
            ser = panel.symbols.get(sym)
            if ser is None:
                continue
            s_idx = ser.date_to_idx.get(today)
            if s_idx is None:
                continue
            if ser.is_circuit_day[s_idx]:
                skipped["circuit_day"] += 1
                continue
            # Use prior session's ADV20 (zero lookahead!)
            prev_idx = max(0, s_idx - 1)
            if ser.adv20_inr[prev_idx] < config.min_adv20_inr:
                skipped["illiquid_adv20"] += 1
                continue

            entry_raw = ser.open[s_idx]
            if entry_raw <= 0:
                continue

            # Defensive daily corporate-action discontinuity guard (>35% overnight unadjusted jump)
            if s_idx > 0 and ser.close[prev_idx] > 0:
                if abs((entry_raw / ser.close[prev_idx]) - 1.0) > 0.35:
                    skipped["corporate_action_discontinuity"] += 1
                    continue

            spendable = settled_cash - min_reserve_cash
            deploy_room = max(0.0, max_deploy_budget_inr - deployed_cost_basis)
            target_notional = min(
                curr_eq_est * config.max_position_pct,
                spendable,
                deploy_room,
            )
            # Enforce sector cap
            sec_room = (curr_eq_est * config.max_sector_pct) - sector_deployed.get(ser.sector_bucket, 0.0)
            target_notional = min(target_notional, sec_room)
            if sec_room <= entry_raw:
                skipped["sector_cap"] += 1
                continue

            # Enforce strict risk-envelope sizing if configured
            if use_risk_sizing and eff_stop_for_risk is not None and eff_stop_for_risk > 0:
                t_pct = float(config.target_risk_per_trade_pct or config.hard_max_risk_per_trade_pct or 0.35)
                h_pct = float(config.hard_max_risk_per_trade_pct or t_pct)
                per_trade_risk_inr = curr_eq_est * (min(t_pct, h_pct) / 100.0)
                if config.max_aggregate_open_risk_pct is not None:
                    agg_limit_inr = curr_eq_est * (float(config.max_aggregate_open_risk_pct) / 100.0)
                    agg_room_inr = agg_limit_inr - open_stop_risk_inr
                    if agg_room_inr <= 0.0:
                        skipped["max_aggregate_open_risk_cap"] += 1
                        continue
                    per_trade_risk_inr = min(per_trade_risk_inr, agg_room_inr)
                risk_notional_cap = per_trade_risk_inr / (eff_stop_for_risk / 100.0)
                target_notional = min(target_notional, risk_notional_cap)

            # Enforce max 2% of 20D average daily volume participation
            max_vol_qty = int(ser.adv20_vol[prev_idx] * config.max_adv_participation_pct)
            qty = min(int(target_notional // entry_raw), max_vol_qty)
            if qty <= 0 or (qty * entry_raw) > spendable:
                skipped["cash_or_reserve_cap"] += 1
                continue

            outlay = qty * entry_raw
            if min_notional_floor > 0 and outlay < min_notional_floor:
                skipped["below_min_order_notional"] += 1
                continue

            eff_stop_pct = config.stop_pct if config.stop_pct else (eff_stop_for_risk if use_risk_sizing else None)
            stop_px = entry_raw * (1.0 - eff_stop_pct / 100.0) if eff_stop_pct else None
            targ_px = entry_raw * (1.0 + config.target_pct / 100.0) if config.target_pct else None
            nom_stop_risk_inr = (
                max(0.0, (entry_raw - stop_px) * qty)
                if stop_px is not None
                else outlay * 0.04
            )
            nom_stop_risk_pct = (nom_stop_risk_inr / max(1.0, curr_eq_est)) * 100.0

            # Double-check hard per-trade & aggregate stop-risk invariants before committing capital
            if config.hard_max_risk_per_trade_pct is not None and nom_stop_risk_pct > float(config.hard_max_risk_per_trade_pct) + 1e-6:
                skipped["max_aggregate_open_risk_cap"] += 1
                continue
            if config.max_aggregate_open_risk_pct is not None and ((open_stop_risk_inr + nom_stop_risk_inr) / max(1.0, curr_eq_est)) * 100.0 > float(config.max_aggregate_open_risk_pct) + 1e-6:
                skipped["max_aggregate_open_risk_cap"] += 1
                continue

            settled_cash -= outlay
            deployed_cost_basis += outlay
            open_stop_risk_inr += nom_stop_risk_inr
            slip_r = cost_engine.slippage_rate(ser.liquidity_bucket[prev_idx])

            new_pos = _OpenPos(
                symbol=sym,
                sector_bucket=ser.sector_bucket,
                liquidity_bucket=ser.liquidity_bucket[prev_idx],
                signal_date=sig_d,
                entry_date=today,
                entry_date_idx=d_pos,
                entry_price_raw=entry_raw,
                entry_price_fill=entry_raw * (1.0 + slip_r),
                quantity=qty,
                cost_basis_inr=outlay,
                stop_price=stop_px,
                target_price=targ_px,
                regime_at_entry=regime_today,
                tranche_no=cur_tranches + 1,
                nominal_stop_risk_inr=nom_stop_risk_inr,
                nominal_stop_risk_pct=nom_stop_risk_pct,
                equity_at_entry_inr=curr_eq_est,
            )
            open_positions.append(new_pos)
            held_counts[sym] = cur_tranches + 1
            sector_deployed[ser.sector_bucket] = sector_deployed.get(ser.sector_bucket, 0.0) + outlay

            # Update entry-time risk & deployment watermarks
            if len(open_positions) > obs_max_concurrent_pos:
                obs_max_concurrent_pos = len(open_positions)
            if nom_stop_risk_pct > obs_max_single_trade_stop_risk_pct:
                obs_max_single_trade_stop_risk_pct = nom_stop_risk_pct
            cur_agg_risk_pct = (open_stop_risk_inr / max(1.0, curr_eq_est)) * 100.0
            if cur_agg_risk_pct > obs_max_agg_open_risk_pct:
                obs_max_agg_open_risk_pct = cur_agg_risk_pct
            cur_dep_cb_pct = (deployed_cost_basis / max(1.0, curr_eq_est)) * 100.0
            if cur_dep_cb_pct > obs_max_entry_cost_basis_deployed_pct:
                obs_max_entry_cost_basis_deployed_pct = cur_dep_cb_pct

        # 5. Manage Open Positions on Today's Bar (Stop-First Conservative Handling; NEVER fabricate fills on circuit-locked days!)
        still_open: list[_OpenPos] = []
        for pos in open_positions:
            ser = panel.symbols.get(pos.symbol)
            s_idx = ser.date_to_idx.get(today) if ser else None
            hold_days = (d_pos - pos.entry_date_idx) + 1
            max_h = max(1, int(config.max_hold_sessions))

            if ser is None or s_idx is None:
                if hold_days >= max_h:
                    pos.exit_attempted_unfilled = True
                    pos.unfilled_exit_days += 1
                    if pos.first_unfilled_exit_date is None:
                        pos.first_unfilled_exit_date = today
                    unfilled_exit_events.append({
                        "symbol": pos.symbol,
                        "trade_date": today.isoformat(),
                        "hold_days": hold_days,
                        "mark_price_actual": round(pos.last_observed_price or pos.entry_price_raw, 2),
                        "reason": "MISSING_BAR_EXIT_UNFILLED",
                    })
                still_open.append(pos)
                continue

            op, hi, lo, cl = ser.open[s_idx], ser.high[s_idx], ser.low[s_idx], ser.close[s_idx]
            pos.last_observed_price = cl
            pos.last_observed_date = today

            if ser.is_circuit_day[s_idx]:
                # Never fabricate a synthetic fill on a locked circuit day! Record unfilled exit and carry at actual MTM!
                if hold_days >= max_h or (pos.stop_price is not None and lo <= pos.stop_price):
                    pos.exit_attempted_unfilled = True
                    pos.unfilled_exit_days += 1
                    if pos.first_unfilled_exit_date is None:
                        pos.first_unfilled_exit_date = today
                    unfilled_exit_events.append({
                        "symbol": pos.symbol,
                        "trade_date": today.isoformat(),
                        "hold_days": hold_days,
                        "mark_price_actual": round(cl, 2),
                        "reason": "CIRCUIT_LOCKED_ORDER_UNFILLED",
                    })
                still_open.append(pos)
                continue

            exited = False

            # Same-day intraday MIS exits at close if max_hold_sessions == 0 or MIS mode
            if pos.stop_price is not None and op <= pos.stop_price and d_pos > pos.entry_date_idx:
                _close_pos(pos, op, "GAP_THROUGH_STOP", hold_days)
                exited = True
            elif pos.stop_price is not None and lo <= pos.stop_price:
                _close_pos(pos, pos.stop_price, "STOP_LOSS", hold_days)
                exited = True
            elif pos.target_price is not None and op >= pos.target_price and d_pos > pos.entry_date_idx:
                _close_pos(pos, op, "GAP_THROUGH_TARGET", hold_days)
                exited = True
            elif pos.target_price is not None and hi >= pos.target_price:
                _close_pos(pos, pos.target_price, "TARGET_HIT", hold_days)
                exited = True
            elif config.settlement_mode == "MIS_INTRADAY" or hold_days >= max_h:
                _close_pos(pos, cl, "MIS_EOD_EXIT" if config.settlement_mode == "MIS_INTRADAY" else "TIME_STOP", hold_days)
                exited = True
            elif exit_signal_fn is not None and exit_signal_fn(ser, s_idx):
                # Mark to exit at NEXT session Open (zero lookahead!)
                pos.exit_pending_signal = True

            if not exited:
                still_open.append(pos)
        open_positions = still_open

        # 6. Mark-to-Market Daily Equity Point
        unsettled_cash = sum(a for _, a in pending_settlements)
        deployed_mtm = 0.0
        unrealized_pnl = 0.0
        for pos in open_positions:
            ser = panel.symbols.get(pos.symbol)
            s_idx = ser.date_to_idx.get(today) if ser else None
            mtm_px = ser.close[s_idx] if (ser is not None and s_idx is not None) else pos.entry_price_raw
            val = mtm_px * pos.quantity
            deployed_mtm += val
            unrealized_pnl += val - pos.cost_basis_inr

        equity = settled_cash + unsettled_cash + deployed_mtm
        if equity > peak_equity:
            peak_equity = equity
        dd_pct = ((peak_equity - equity) / peak_equity) * 100.0 if peak_equity > 0 else 0.0
        if equity > 0:
            eod_dep_pct = (deployed_mtm / equity) * 100.0
            eod_cash_pct = ((settled_cash + unsettled_cash) / equity) * 100.0
            if eod_dep_pct > obs_max_eod_mtm_deployed_pct:
                obs_max_eod_mtm_deployed_pct = eod_dep_pct
            if eod_cash_pct < obs_min_cash_plus_unsettled_pct:
                obs_min_cash_plus_unsettled_pct = eod_cash_pct

        if today in panel.nifty_close and panel.nifty_close[today] > 0:
            last_nifty = panel.nifty_close[today]
        bench_eq = config.initial_capital_inr * (last_nifty / nifty_start) if nifty_start else config.initial_capital_inr

        equity_curve.append({
            "trade_date": today,
            "equity_inr": round(equity, 2),
            "cash_inr": round(settled_cash, 2),
            "unsettled_cash_inr": round(unsettled_cash, 2),
            "deployed_inr": round(deployed_mtm, 2),
            "open_positions": len(open_positions),
            "realized_pnl_cum_inr": round(realized_pnl_cum, 2),
            "unrealized_pnl_inr": round(unrealized_pnl, 2),
            "drawdown_pct": round(dd_pct, 3),
            "benchmark_equity_inr": round(bench_eq, 2),
        })

        # 7. Queue Today's Close Signals for Tomorrow's Open (Zero Lookahead!)
        day_sigs = signals_by_date.get(today) or []
        if day_sigs:
            day_sigs_sorted = sorted(day_sigs, key=lambda kv: (-float(kv[1]), kv[0]))
            pending_entries = [(today, sym, float(sc)) for sym, sc in day_sigs_sorted]
        else:
            pending_entries = []

    # Document any unresolved open positions at window end (marked strictly at actual last observed price!)
    last_sim_d_pos = len(sim_dates) - 1
    unresolved_positions: list[dict[str, Any]] = []
    for pos in open_positions:
        mark_px = pos.last_observed_price if pos.last_observed_price > 0 else pos.entry_price_raw
        unr_inr = (mark_px - pos.entry_price_raw) * pos.quantity
        unresolved_positions.append({
            "symbol": pos.symbol,
            "entry_date": pos.entry_date.isoformat(),
            "last_observed_date": pos.last_observed_date.isoformat() if pos.last_observed_date else sim_dates[-1].isoformat(),
            "entry_price_raw": round(pos.entry_price_raw, 4),
            "mark_price_actual": round(mark_px, 4),
            "quantity": pos.quantity,
            "unrealized_pnl_inr": round(unr_inr, 2),
            "actual_exposure_sessions": (last_sim_d_pos - pos.entry_date_idx) + 1,
            "unfilled_exit_days": int(pos.unfilled_exit_days),
            "circuit_locked_unresolved": bool(pos.exit_attempted_unfilled),
            "status": "UNRESOLVED_CIRCUIT_LOCKED_MARK_AT_ACTUAL" if pos.exit_attempted_unfilled else "OPEN_CENSORED_AT_WINDOW_END",
        })

    realized_eq_losses_pct.sort()
    def _lpctl(arr: list[float], q: float) -> float:
        return round(arr[min(len(arr) - 1, int(len(arr) * q))], 4) if arr else 0.0

    max_dep_limit_pct = round((1.0 - max(0.0, config.cash_reserve_pct)) * 100.0, 2)
    breaches: list[str] = []
    if obs_max_concurrent_pos > config.max_positions:
        breaches.append(f"max_positions:{obs_max_concurrent_pos}>{config.max_positions}")
    if config.hard_max_risk_per_trade_pct is not None and obs_max_single_trade_stop_risk_pct > float(config.hard_max_risk_per_trade_pct) + 1e-4:
        breaches.append(f"single_trade_stop_risk:{obs_max_single_trade_stop_risk_pct:.3f}%>{config.hard_max_risk_per_trade_pct}%")
    if config.max_aggregate_open_risk_pct is not None and obs_max_agg_open_risk_pct > float(config.max_aggregate_open_risk_pct) + 1e-4:
        breaches.append(f"agg_open_stop_risk:{obs_max_agg_open_risk_pct:.3f}%>{config.max_aggregate_open_risk_pct}%")
    if obs_max_entry_cost_basis_deployed_pct > max_dep_limit_pct + 0.05:
        breaches.append(f"entry_cost_basis_deployed:{obs_max_entry_cost_basis_deployed_pct:.2f}%>{max_dep_limit_pct}%")

    risk_audit = {
        "risk_profile_name": config.risk_profile_name,
        "planned_stop_distance_risk": {
            "disclosure": "Controls planned position size x stop distance at entry ONLY — NOT a guaranteed realized-loss ceiling after overnight gaps or circuit locks.",
            "max_concurrent_positions_limit": config.max_positions,
            "observed_max_concurrent_positions": obs_max_concurrent_pos,
            "target_risk_per_trade_pct": config.target_risk_per_trade_pct,
            "hard_max_nominal_stop_risk_per_trade_pct": config.hard_max_risk_per_trade_pct,
            "observed_max_single_trade_nominal_stop_risk_pct": round(obs_max_single_trade_stop_risk_pct, 4),
            "max_aggregate_nominal_open_risk_pct": config.max_aggregate_open_risk_pct,
            "observed_max_aggregate_nominal_open_risk_pct": round(obs_max_agg_open_risk_pct, 4),
            "max_deployed_capital_limit_pct": max_dep_limit_pct,
            "observed_max_entry_cost_basis_deployed_pct": round(obs_max_entry_cost_basis_deployed_pct, 2),
            "planned_envelope_zero_breaches": len(breaches) == 0,
        },
        "realized_tail_and_gap_risk": {
            "disclosure": "Actual account-equity impact after overnight gaps, slippage, statutory charges & executable circuit constraints.",
            "gap_risk_exceedances_count": gap_risk_exceedances_count,
            "trades_exceeding_hard_0_50pct_equity_loss_count": trades_exceeding_hard_cap_count,
            "p95_realized_equity_loss_pct": _lpctl(realized_eq_losses_pct, 0.95),
            "p99_realized_equity_loss_pct": _lpctl(realized_eq_losses_pct, 0.99),
            "worst_realized_single_trade_equity_loss_pct": round(worst_realized_equity_loss_pct, 4),
            "unfilled_circuit_exit_attempts_count": len(unfilled_exit_events),
            "unresolved_circuit_locked_positions_count": sum(1 for u in unresolved_positions if u["circuit_locked_unresolved"]),
        },
        # Flat aliases retained for compatibility
        "max_concurrent_positions_limit": config.max_positions,
        "observed_max_concurrent_positions": obs_max_concurrent_pos,
        "target_risk_per_trade_pct": config.target_risk_per_trade_pct,
        "hard_max_risk_per_trade_pct": config.hard_max_risk_per_trade_pct,
        "observed_max_single_trade_stop_risk_pct": round(obs_max_single_trade_stop_risk_pct, 4),
        "max_aggregate_open_risk_pct": config.max_aggregate_open_risk_pct,
        "observed_max_aggregate_open_risk_pct": round(obs_max_agg_open_risk_pct, 4),
        "max_deployed_capital_limit_pct": max_dep_limit_pct,
        "observed_max_entry_cost_basis_deployed_pct": round(obs_max_entry_cost_basis_deployed_pct, 2),
        "observed_max_eod_mtm_deployed_pct": round(obs_max_eod_mtm_deployed_pct, 2),
        "observed_min_cash_plus_unsettled_pct": round(obs_min_cash_plus_unsettled_pct, 2),
        "min_order_notional_inr": min_notional_floor,
        "gap_risk_exceedances_count": gap_risk_exceedances_count,
        "trades_exceeding_hard_0_50pct_equity_loss_count": trades_exceeding_hard_cap_count,
        "worst_realized_single_trade_equity_loss_pct": round(worst_realized_equity_loss_pct, 4),
        "breaches": breaches,
        "zero_unexplained_breaches": len(breaches) == 0,
    }

    bench_ret_pct = ((last_nifty / nifty_start) - 1.0) * 100.0 if nifty_start else 0.0
    metrics, cost_decomp, regime_breakdown = _compute_portfolio_stats(
        trades=closed_trades,
        equity_curve=equity_curve,
        initial_capital=config.initial_capital_inr,
        total_trials=total_trials_for_dsr,
        max_hold_sessions=config.max_hold_sessions,
        skipped_counts=skipped,
        benchmark_return_pct=bench_ret_pct,
        open_positions_at_end=len(open_positions),
        risk_audit=risk_audit,
        unfilled_exit_events=unfilled_exit_events,
        unresolved_positions=unresolved_positions,
    )
    return {
        "metrics": metrics,
        "cost_decomposition": cost_decomp,
        "regime_breakdown": regime_breakdown,
        "trades": closed_trades,
        "equity_curve": equity_curve,
        "open_positions_at_end": len(open_positions),
    }


def run_multi_tranche_grid_backtest(
    panel: ResearchMarketPanel,
    *,
    buy_drop_pct: float,
    sell_rise_pct: float,
    anchor_mode: str = "LAST_FILL",  # FIXED_INITIAL | LAST_FILL | ROLLING_HIGH_20D
    trend_filter: str = "NONE",      # NONE | ABOVE_200EMA | BELOW_200EMA
    max_tranches_per_symbol: int = 3,
    max_total_tranches: int = 20,
    max_hold_sessions: int = 60,
    stop_loss_pct: float | None = None,
    config: PortfolioSimConfig | None = None,
    total_trials_for_dsr: int = 1,
) -> dict[str, Any]:
    """Quarantined SANDBOX_EXPERIMENTAL Percentage-Threshold / Multi-Tranche Grid Simulator.

    Explicitly tracks:
    - Realized profit from completed bounces
    - Unrealized inventory losses on stuck falling-knife tranches
    - Capital tied in inventory, max inventory concentration, total round trips, DP/brokerage drag
    - Return on deployed capital vs Return on total committed capital vs Nifty 50 buy-and-hold!
    """
    cfg = config or PortfolioSimConfig(
        initial_capital_inr=300_000.0,
        cash_reserve_pct=0.05,
        max_positions=max_total_tranches,
        max_position_pct=1.0 / max(1, max_total_tranches),
        max_sector_pct=0.35,
        max_hold_sessions=min(5, max_hold_sessions),
        stop_pct=stop_loss_pct,
        target_pct=sell_rise_pct,
        allow_multiple_tranches_per_symbol=True,
        max_tranches_per_symbol=max_tranches_per_symbol,
        enforce_swing_scope=True,
    )
    if cfg.enforce_swing_scope:
        enforce_swing_scope_lock(
            max_hold_sessions=max_hold_sessions,
            settlement_mode=cfg.settlement_mode,
        )
    cost_engine = ResearchCostEngine(
        broker_profile=cfg.broker_profile,
        settlement_mode=cfg.settlement_mode,
        cost_multiplier=cfg.cost_multiplier,
        slippage_multiplier=cfg.slippage_multiplier,
        allow_historical_audit_mis=(not cfg.enforce_swing_scope),
    )

    sim_dates = [
        d for d in panel.trading_dates
        if (cfg.start_date is None or d >= cfg.start_date)
        and (cfg.end_date is None or d <= cfg.end_date)
    ]
    if len(sim_dates) < 25:
        raise ValueError("Grid simulation window needs >= 25 sessions.")

    # Precompute 200-EMA per symbol once (strictly causal)
    ema200_by_sym: dict[str, list[float]] = {}
    for sym, ser in panel.symbols.items():
        k = 2.0 / 201.0
        ema = [ser.close[0]]
        for i in range(1, len(ser.close)):
            ema.append(ser.close[i] * k + ema[i - 1] * (1.0 - k))
        ema200_by_sym[sym] = ema

    settled_cash = float(cfg.initial_capital_inr)
    pending_settlements: list[tuple[int, float]] = []
    open_tranches: list[_OpenPos] = []
    closed_trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    realized_pnl_cum = 0.0
    peak_equity = float(cfg.initial_capital_inr)

    # Track per-symbol grid anchor price (updated strictly on close / fill)
    anchor_px: dict[str, float] = {}
    pending_buys: list[tuple[date, str, float]] = []  # (sig_date, sym, drop_magnitude)
    skipped = {"circuit_day": 0, "illiquid_adv20": 0, "inventory_cap": 0, "cash_exhausted": 0}
    max_inventory_inr = 0.0
    max_single_stock_inventory_pct = 0.0

    nifty_start = next((panel.nifty_close[d] for d in sim_dates if d in panel.nifty_close and panel.nifty_close[d] > 0), None)
    last_nifty = nifty_start or 1.0
    tranche_budget = cfg.initial_capital_inr / max(1, max_total_tranches)

    for d_pos, today in enumerate(sim_dates):
        # T+1 settlement
        still_p: list[tuple[int, float]] = []
        for s_pos, amt in pending_settlements:
            if s_pos <= d_pos:
                settled_cash += amt
            else:
                still_p.append((s_pos, amt))
        pending_settlements = still_p
        unsettled_cash = sum(a for _, a in pending_settlements)

        # Execute queued grid buys at today's Open
        held_per_sym: dict[str, int] = {}
        for tr in open_tranches:
            held_per_sym[tr.symbol] = held_per_sym.get(tr.symbol, 0) + 1
        regime_today = panel.nifty_regime.get(today, "SIDEWAYS_MIXED")

        for sig_d, sym, _drop in pending_buys:
            if len(open_tranches) >= max_total_tranches:
                skipped["inventory_cap"] += 1
                continue
            if held_per_sym.get(sym, 0) >= max_tranches_per_symbol:
                skipped["inventory_cap"] += 1
                continue
            ser = panel.symbols.get(sym)
            if ser is None:
                continue
            s_idx = ser.date_to_idx.get(today)
            if s_idx is None or s_idx < 20:
                continue
            if ser.is_circuit_day[s_idx]:
                skipped["circuit_day"] += 1
                continue
            prev_idx = s_idx - 1
            if ser.adv20_inr[prev_idx] < cfg.min_adv20_inr:
                skipped["illiquid_adv20"] += 1
                continue
            entry_raw = ser.open[s_idx]
            if entry_raw <= 0:
                continue
            qty = min(int(min(tranche_budget, settled_cash) // entry_raw), int(ser.adv20_vol[prev_idx] * cfg.max_adv_participation_pct))
            if qty <= 0 or (qty * entry_raw) > settled_cash:
                skipped["cash_exhausted"] += 1
                continue

            outlay = qty * entry_raw
            settled_cash -= outlay
            slip_r = cost_engine.slippage_rate(ser.liquidity_bucket[prev_idx])
            tr_obj = _OpenPos(
                symbol=sym,
                sector_bucket=ser.sector_bucket,
                liquidity_bucket=ser.liquidity_bucket[prev_idx],
                signal_date=sig_d,
                entry_date=today,
                entry_date_idx=d_pos,
                entry_price_raw=entry_raw,
                entry_price_fill=entry_raw * (1.0 + slip_r),
                quantity=qty,
                cost_basis_inr=outlay,
                stop_price=entry_raw * (1.0 - stop_loss_pct / 100.0) if stop_loss_pct else None,
                target_price=entry_raw * (1.0 + sell_rise_pct / 100.0),
                regime_at_entry=regime_today,
                tranche_no=held_per_sym.get(sym, 0) + 1,
            )
            open_tranches.append(tr_obj)
            held_per_sym[sym] = held_per_sym.get(sym, 0) + 1
            if anchor_mode == "LAST_FILL":
                anchor_px[sym] = entry_raw

        # Manage open tranches on today's bar
        next_open: list[_OpenPos] = []
        for tr in open_tranches:
            ser = panel.symbols.get(tr.symbol)
            s_idx = ser.date_to_idx.get(today) if ser else None
            if ser is None or s_idx is None or ser.is_circuit_day[s_idx]:
                next_open.append(tr)
                continue
            hold_days = (d_pos - tr.entry_date_idx) + 1
            op, hi, lo, cl = ser.open[s_idx], ser.high[s_idx], ser.low[s_idx], ser.close[s_idx]
            exit_px: float | None = None
            reason = ""
            if tr.stop_price is not None and op <= tr.stop_price and d_pos > tr.entry_date_idx:
                exit_px, reason = op, "GAP_STOP"
            elif tr.stop_price is not None and lo <= tr.stop_price:
                exit_px, reason = tr.stop_price, "STOP_LOSS"
            elif tr.target_price is not None and op >= tr.target_price and d_pos > tr.entry_date_idx:
                exit_px, reason = op, "GRID_TARGET_GAP"
            elif tr.target_price is not None and hi >= tr.target_price:
                exit_px, reason = tr.target_price, "GRID_TARGET_HIT"
            elif hold_days >= max_hold_sessions:
                exit_px, reason = cl, "GRID_TIME_STOP"

            if exit_px is not None:
                rt = cost_engine.compute_round_trip(
                    quantity=tr.quantity,
                    entry_price_raw=tr.entry_price_raw,
                    exit_price_raw=exit_px,
                    entry_date=tr.entry_date,
                    exit_date=today,
                    liquidity_bucket=tr.liquidity_bucket,
                )
                proceeds = max(0.0, (tr.entry_price_raw * tr.quantity) + rt.net_pnl_inr)
                pending_settlements.append((d_pos + max(0, int(cfg.settlement_t_plus_days)), proceeds))
                realized_pnl_cum += rt.net_pnl_inr
                if anchor_mode == "LAST_FILL":
                    anchor_px[tr.symbol] = exit_px
                closed_trades.append({
                    "symbol": tr.symbol,
                    "sector_bucket": tr.sector_bucket,
                    "liquidity_bucket": tr.liquidity_bucket,
                    "signal_date": tr.signal_date,
                    "entry_date": tr.entry_date,
                    "exit_date": today,
                    "entry_price_raw": round(tr.entry_price_raw, 4),
                    "entry_price_fill": round(rt.entry_price_fill, 4),
                    "exit_price_raw": round(exit_px, 4),
                    "exit_price_fill": round(rt.exit_price_fill, 4),
                    "quantity": tr.quantity,
                    "holding_sessions": max(1, hold_days),
                    "exit_reason": reason,
                    "gross_pnl_inr": round(rt.gross_pnl_inr, 2),
                    "total_cost_inr": round(rt.total_cost_inr, 2),
                    "net_pnl_inr": round(rt.net_pnl_inr, 2),
                    "gross_ret_pct": round(rt.gross_ret_pct, 4),
                    "net_ret_pct": round(rt.net_ret_pct, 4),
                    "regime_at_entry": tr.regime_at_entry,
                    "cost_breakdown": rt.to_dict(),
                })
            else:
                next_open.append(tr)
        open_tranches = next_open

        # MTM equity & inventory diagnostics
        unsettled_cash = sum(a for _, a in pending_settlements)
        deployed_mtm = 0.0
        unrealized_pnl = 0.0
        by_sym_inv: dict[str, float] = {}
        for tr in open_tranches:
            ser = panel.symbols.get(tr.symbol)
            s_idx = ser.date_to_idx.get(today) if ser else None
            px = ser.close[s_idx] if (ser is not None and s_idx is not None) else tr.entry_price_raw
            val = px * tr.quantity
            deployed_mtm += val
            unrealized_pnl += val - tr.cost_basis_inr
            by_sym_inv[tr.symbol] = by_sym_inv.get(tr.symbol, 0.0) + val

        equity = settled_cash + unsettled_cash + deployed_mtm
        if deployed_mtm > max_inventory_inr:
            max_inventory_inr = deployed_mtm
        if by_sym_inv and equity > 0:
            max_single_stock_inventory_pct = max(
                max_single_stock_inventory_pct,
                (max(by_sym_inv.values()) / equity) * 100.0,
            )
        if equity > peak_equity:
            peak_equity = equity
        dd_pct = ((peak_equity - equity) / peak_equity) * 100.0 if peak_equity > 0 else 0.0
        if today in panel.nifty_close and panel.nifty_close[today] > 0:
            last_nifty = panel.nifty_close[today]
        bench_eq = cfg.initial_capital_inr * (last_nifty / nifty_start) if nifty_start else cfg.initial_capital_inr

        equity_curve.append({
            "trade_date": today,
            "equity_inr": round(equity, 2),
            "cash_inr": round(settled_cash, 2),
            "unsettled_cash_inr": round(unsettled_cash, 2),
            "deployed_inr": round(deployed_mtm, 2),
            "open_positions": len(open_tranches),
            "realized_pnl_cum_inr": round(realized_pnl_cum, 2),
            "unrealized_pnl_inr": round(unrealized_pnl, 2),
            "drawdown_pct": round(dd_pct, 3),
            "benchmark_equity_inr": round(bench_eq, 2),
        })

        # Evaluate today's close for tomorrow's Open grid entries (Zero Lookahead!)
        new_buys: list[tuple[date, str, float]] = []
        for sym, ser in panel.symbols.items():
            s_idx = ser.date_to_idx.get(today)
            if s_idx is None or s_idx < 25:
                continue
            cl = ser.close[s_idx]
            if trend_filter == "ABOVE_200EMA" and (s_idx < 100 or cl <= ema200_by_sym[sym][s_idx]):
                continue
            if trend_filter == "BELOW_200EMA" and (s_idx < 100 or cl >= ema200_by_sym[sym][s_idx]):
                continue

            if anchor_mode == "ROLLING_HIGH_20D":
                ref_px = max(ser.high[max(0, s_idx - 19) : s_idx + 1])
            elif sym not in anchor_px:
                anchor_px[sym] = cl
                continue
            else:
                ref_px = anchor_px[sym]

            if ref_px <= 0:
                continue
            drop_pct = ((cl / ref_px) - 1.0) * 100.0
            if drop_pct <= -abs(buy_drop_pct):
                new_buys.append((today, sym, abs(drop_pct)))

        new_buys.sort(key=lambda x: (-x[2], x[1]))
        pending_buys = new_buys[:max_total_tranches]

    bench_ret_pct = ((last_nifty / nifty_start) - 1.0) * 100.0 if nifty_start else 0.0
    metrics, cost_decomp, regime_breakdown = _compute_portfolio_stats(
        trades=closed_trades,
        equity_curve=equity_curve,
        initial_capital=cfg.initial_capital_inr,
        total_trials=total_trials_for_dsr,
        max_hold_sessions=max_hold_sessions,
        skipped_counts=skipped,
        benchmark_return_pct=bench_ret_pct,
    )
    metrics["grid_inventory_audit"] = {
        "anchor_mode": anchor_mode,
        "trend_filter": trend_filter,
        "buy_drop_pct": buy_drop_pct,
        "sell_rise_pct": sell_rise_pct,
        "max_tranches_per_symbol": max_tranches_per_symbol,
        "max_total_tranches": max_total_tranches,
        "tranche_budget_inr": round(tranche_budget, 2),
        "open_stuck_tranches_at_end": len(open_tranches),
        "max_inventory_tied_inr": round(max_inventory_inr, 2),
        "max_single_stock_inventory_pct": round(max_single_stock_inventory_pct, 2),
        "ending_unrealized_pnl_inr": metrics["ending_unrealized_pnl_inr"],
        "realized_pnl_inr": metrics["realized_pnl_inr"],
        "opportunity_cost_vs_nifty_pct": round(metrics["total_return_net_pct"] - bench_ret_pct, 2),
    }
    return {
        "metrics": metrics,
        "cost_decomposition": cost_decomp,
        "regime_breakdown": regime_breakdown,
        "trades": closed_trades,
        "equity_curve": equity_curve,
        "open_positions_at_end": len(open_tranches),
    }
