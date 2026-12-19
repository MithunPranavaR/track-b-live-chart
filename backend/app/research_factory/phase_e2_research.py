"""Phase E2.3 (High-Payoff Catalyst Research) & Phase E2.4 (Controlled Conditional Feature Discovery).

STRICT SCOPE LOCK (`SWING_CNC_1_TO_5_SESSIONS`):
- All strategies are long-only NSE cash equities under CNC Delivery charges, max 1..5 trading sessions.
- Strict Point-in-Time event alignment (`stock_event_records.reaction_session_date`, never post-close lookahead).
- Every experiment records matched-horizon multi-seed placebo excess & z-score, Cost x2 stress,
  15-factor loss attribution, incremental value vs standalone parents, and 10-dimension Skeptic audit.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.pattern_event_intel.models import StockEventRecord
from app.research_factory.backtest_engine import PortfolioSimConfig, run_event_driven_portfolio_backtest
from app.research_factory.cost_model import SWING_CANONICAL_PROFILE, load_research_governance
from app.research_factory.data_layer import ResearchMarketPanel
from app.research_factory.loss_diagnostics import compute_15_factor_loss_attribution
from app.research_factory.models import RfExperimentRegistry
from app.research_factory.placebo_engine import load_macro_series_map, score_strategy_against_placebo
from app.research_factory.registry_service import (
    compute_experiment_config_hash,
    enforce_sealed_holdout_guard,
    ensure_global_ledger_and_backfill_trials,
    evaluate_locked_pass_gates,
    persist_experiment_run,
)
from app.research_factory.signal_library import PrecomputedIndicators, generate_feature_signals
from app.research_factory.strategy_zoo import run_skeptic_audit
from app.research_factory.swing_entry_engine import (
    Intraday15mStore,
    load_genuine_15m_discovery_store,
    simulate_intraday_entry_variant,
)

ORDER_WIN_KEYS = {
    "major_contract_awarded",
    "new_order_received",
    "letter_of_award_loa",
    "contract_signing",
    "defence_order_win",
    "export_contract",
    "government_contract_award",
    "epc_contract_award",
    "letter_of_intent_loi",
}
PROMOTER_BUY_KEYS = {
    "promoter_open_market_purchase",
    "promoter_shareholding_increase",
    "insider_buying",
}
POSITIVE_OFFICIAL_KEYS = ORDER_WIN_KEYS | PROMOTER_BUY_KEYS | {
    "memorandum_of_understanding_mou",
    "buyback_announcement",
    "credit_rating_upgrade",
    "promoter_share_pledge_release",
    "production_capacity_expansion",
    "commercial_production_commencement",
    "patent_granted",
}
RESULTS_KEYS = {
    "quarterly_results_q1",
    "quarterly_results_q2",
    "quarterly_results_q3",
    "annual_results_q4_fy",
    "unaudited_financial_results",
    "audited_financial_results",
}


@dataclass
class PitEventLookup:
    promoter_buy_dates_by_sym: dict[str, list[date]]
    promoter_cluster_set: set[tuple[str, date]]
    order_win_set: set[tuple[str, date]]
    xbrl_pos_growth_set: set[tuple[str, date]]
    results_any_set: set[tuple[str, date]]
    positive_official_set: set[tuple[str, date]]
    any_official_announcement_set: set[tuple[str, date]]
    total_events_loaded: int
    exact_ist_pct: float


def load_pit_catalyst_lookup(
    session: Session,
    *,
    allowed_symbols: set[str],
    start_date: date,
    end_date: date,
) -> PitEventLookup:
    """Load strictly PIT-aligned official NSE events within discovery window (reaction_session_date)."""
    rows = session.execute(
        select(
            StockEventRecord.symbol,
            StockEventRecord.reaction_session_date,
            StockEventRecord.canonical_event_key,
            StockEventRecord.proxy_surprise_tier,
            StockEventRecord.timing_precision,
            StockEventRecord.event_nature,
        ).where(
            StockEventRecord.reaction_session_date >= start_date,
            StockEventRecord.reaction_session_date <= end_date,
            StockEventRecord.symbol.in_(list(allowed_symbols)),
        )
    ).all()

    prom_by_sym: dict[str, set[date]] = {}
    order_set: set[tuple[str, date]] = set()
    xbrl_pos: set[tuple[str, date]] = set()
    res_any: set[tuple[str, date]] = set()
    pos_off: set[tuple[str, date]] = set()
    any_ann: set[tuple[str, date]] = set()
    exact_cnt = 0

    for sym, rdate, key, surprise, tprec, nature in rows:
        if tprec == "EXACT_IST_TIMESTAMP":
            exact_cnt += 1
        k = str(key or "").lower()
        any_ann.add((sym, rdate))
        if k in PROMOTER_BUY_KEYS:
            prom_by_sym.setdefault(sym, set()).add(rdate)
            pos_off.add((sym, rdate))
        if k in ORDER_WIN_KEYS:
            order_set.add((sym, rdate))
            pos_off.add((sym, rdate))
        if k in POSITIVE_OFFICIAL_KEYS:
            pos_off.add((sym, rdate))
        if k in RESULTS_KEYS:
            res_any.add((sym, rdate))
        if str(surprise or "").upper() == "PROXY_POSITIVE_GROWTH":
            xbrl_pos.add((sym, rdate))
            pos_off.add((sym, rdate))

    # Detect promoter buying clusters: >= 2 verified promoter buys within trailing 21 calendar days (<= 15 sessions)
    prom_sorted: dict[str, list[date]] = {}
    cluster_set: set[tuple[str, date]] = set()
    for sym, dset in prom_by_sym.items():
        dl = sorted(dset)
        prom_sorted[sym] = dl
        for i, d_cur in enumerate(dl):
            if i >= 1 and (d_cur - dl[i - 1]).days <= 21:
                cluster_set.add((sym, d_cur))

    tot = len(rows)
    return PitEventLookup(
        promoter_buy_dates_by_sym=prom_sorted,
        promoter_cluster_set=cluster_set,
        order_win_set=order_set,
        xbrl_pos_growth_set=xbrl_pos,
        results_any_set=res_any,
        positive_official_set=pos_off,
        any_official_announcement_set=any_ann,
        total_events_loaded=tot,
        exact_ist_pct=round((exact_cnt / tot * 100.0), 2) if tot else 0.0,
    )


def _run_and_persist_e2_experiment(
    session: Session,
    *,
    panel: ResearchMarketPanel,
    multi_seed_placebo: dict[str, Any],
    signals: dict[date, list[tuple[str, float]]],
    experiment_kind: str,
    strategy_family: str,
    code_key: str,
    title: str,
    hypothesis_text: str,
    economic_rationale: str,
    entry_spec: dict[str, Any],
    exit_spec: dict[str, Any],
    broker_profile: str = "ZERODHA",
    hold_days: int = 5,
    stop_pct: float | None = 3.5,
    target_pct: float | None = 5.5,
    parent_experiment_id: str | None = None,
    pit_qualification: str = "SURVIVORSHIP_UPPER_BOUND",
    extra_metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Unified immutable Phase E2 evaluator with multi-seed matched placebo, Cost x2, 15-factor loss diag & Skeptic."""
    gov = load_research_governance()
    ledger = ensure_global_ledger_and_backfill_trials(session)
    disc_start = ledger.discovery_start_date
    disc_end = ledger.discovery_end_date
    enforce_sealed_holdout_guard(ledger, end_date=disc_end, allow_sealed_holdout=False)

    bp = broker_profile.upper()
    span_years = round(((disc_end - disc_start).days / 365.25), 2)
    cfg_dict = {
        "kind": experiment_kind,
        "code_key": code_key,
        "broker_profile": bp,
        "hold_days": hold_days,
        "stop_pct": stop_pct,
        "target_pct": target_pct,
        "entry_spec": entry_spec,
        "exit_spec": exit_spec,
        "profile": SWING_CANONICAL_PROFILE,
        "cost_model_version": gov.cost_model_version,
        "dataset_version": panel.dataset_version,
        "window": [disc_start.isoformat(), disc_end.isoformat()],
    }
    chash = compute_experiment_config_hash(cfg_dict)
    existing = session.scalar(select(RfExperimentRegistry).where(RfExperimentRegistry.config_hash == chash))
    if existing is not None:
        return {
            "experiment_id": existing.experiment_id,
            "code_key": code_key,
            "title": existing.title,
            "deduplicated_cached": True,
            "gate_verdict": existing.gate_verdict,
            "total_trades": existing.total_trades,
            "win_rate_pct": existing.win_rate_pct,
            "gross_expectancy_pct": existing.gross_expectancy_pct,
            "net_expectancy_pct": existing.net_expectancy_pct,
            "placebo_matched_net_pct": existing.placebo_matched_net_pct,
            "excess_vs_placebo_net_pct": existing.excess_vs_placebo_net_pct,
            "placebo_z_score": existing.placebo_z_score,
            "cost_2x_expectancy_pct": existing.cost_2x_expectancy_pct,
            "net_profit_factor": existing.net_profit_factor,
            "max_drawdown_pct": existing.max_drawdown_pct,
            "newey_west_t": existing.newey_west_t,
            "dsr_prob": existing.dsr_prob,
            "loss_attribution": json.loads(existing.loss_attribution_json or "{}"),
            "skeptic_audit": json.loads(existing.skeptic_audit_json or "{}"),
            "metrics": json.loads(existing.metrics_json or "{}"),
        }

    sim_cfg = PortfolioSimConfig(
        initial_capital_inr=300_000.0,
        cash_reserve_pct=0.25,
        max_positions=5,
        max_position_pct=0.15,
        max_sector_pct=0.40,
        max_hold_sessions=hold_days,
        stop_pct=stop_pct,
        target_pct=target_pct,
        broker_profile=bp,
        settlement_mode="CNC_DELIVERY",
        enforce_pit_membership=False,
        enforce_swing_scope=True,
        start_date=disc_start,
        end_date=disc_end,
    )
    base = run_event_driven_portfolio_backtest(
        panel, signals, sim_cfg, total_trials_for_dsr=ledger.total_trials_count + 1
    )
    stress = run_event_driven_portfolio_backtest(
        panel, signals, PortfolioSimConfig(**{**sim_cfg.__dict__, "cost_multiplier": 2.0, "slippage_multiplier": 2.0})
    )
    m = dict(base["metrics"])
    m["cost_2x_expectancy_pct"] = stress["metrics"]["net_expectancy_pct"]
    if extra_metrics:
        m.update(extra_metrics)

    pl = score_strategy_against_placebo(
        gross_expectancy_pct=float(m["gross_expectancy_pct"]),
        net_expectancy_pct=float(m["net_expectancy_pct"]),
        trades=base["trades"],
        multi_seed_dist=multi_seed_placebo,
        fallback_horizon=hold_days,
    )
    m["placebo_matched"] = pl
    m["excess_vs_placebo_gross_pct"] = pl["excess_vs_placebo_gross_pct"]
    m["excess_vs_placebo_net_pct"] = pl["excess_vs_placebo_net_pct"]
    m["placebo_z_score"] = pl["placebo_z_score"]

    loss_attr = compute_15_factor_loss_attribution(
        trades=base["trades"],
        cost_decomposition=base["cost_decomposition"],
        regime_breakdown=base["regime_breakdown"],
        skipped_orders=m.get("skipped_orders") or {},
        panel=panel,
        matched_placebo_net_pct=pl["matched_net_mean_pct"],
    )
    gate_eval = evaluate_locked_pass_gates(
        m, total_trials=ledger.total_trials_count + 1, settlement_mode="CNC_DELIVERY", history_years=span_years
    )
    skeptic = run_skeptic_audit(
        metrics=m,
        gate_eval=gate_eval,
        survivorship_flag="SURVIVORSHIP_UPPER_BOUND",
        strategy_family=strategy_family,
        total_trials=ledger.total_trials_count + 1,
        history_years=span_years,
        holding_horizon_days=hold_days,
        settlement_mode="CNC_DELIVERY",
    )

    rec = persist_experiment_run(
        session,
        config_hash=chash,
        experiment_kind=experiment_kind,
        strategy_family=strategy_family,
        title=title,
        hypothesis_text=hypothesis_text,
        economic_rationale=economic_rationale,
        policy_lane="CORE_5D_LONG_ONLY",
        scope_category="SWING_1_TO_5D",
        execution_profile=SWING_CANONICAL_PROFILE,
        holding_horizon_days=hold_days,
        excess_vs_placebo_gross_pct=pl["excess_vs_placebo_gross_pct"],
        excess_vs_placebo_net_pct=pl["excess_vs_placebo_net_pct"],
        pit_qualification=pit_qualification,
        placebo_matched_net_pct=pl["matched_net_mean_pct"],
        placebo_z_score=pl["placebo_z_score"],
        entry_spec=entry_spec,
        exit_spec=exit_spec,
        loss_attribution=loss_attr,
        parent_experiment_id=parent_experiment_id,
        source_origin="LIBRARY",
        dataset_version=panel.dataset_version,
        cost_model_version=gov.cost_model_version,
        broker_profile=bp,
        settlement_mode="CNC_DELIVERY",
        universe_mode="CANONICAL_10_INDICES",
        survivorship_flag="SURVIVORSHIP_UPPER_BOUND",
        start_date=disc_start,
        end_date=disc_end,
        uses_sealed_holdout=False,
        config_dict=cfg_dict,
        metrics=m,
        cost_decomposition=base["cost_decomposition"],
        regime_breakdown=base["regime_breakdown"],
        gate_eval=gate_eval,
        skeptic_audit=skeptic,
        trades=base["trades"][:5000],
        equity_curve=base["equity_curve"],
    )
    return {
        "experiment_id": rec.experiment_id,
        "code_key": code_key,
        "title": rec.title,
        "deduplicated_cached": False,
        "gate_verdict": rec.gate_verdict,
        "total_trades": rec.total_trades,
        "win_rate_pct": rec.win_rate_pct,
        "gross_expectancy_pct": rec.gross_expectancy_pct,
        "net_expectancy_pct": rec.net_expectancy_pct,
        "placebo_matched_net_pct": pl["matched_net_mean_pct"],
        "excess_vs_placebo_net_pct": pl["excess_vs_placebo_net_pct"],
        "placebo_z_score": pl["placebo_z_score"],
        "cost_2x_expectancy_pct": rec.cost_2x_expectancy_pct,
        "net_profit_factor": rec.net_profit_factor,
        "max_drawdown_pct": rec.max_drawdown_pct,
        "newey_west_t": rec.newey_west_t,
        "dsr_prob": rec.dsr_prob,
        "loss_attribution": loss_attr,
        "skeptic_audit": skeptic,
        "metrics": m,
    }


def run_e2_high_payoff_catalyst_suite(
    session: Session,
    *,
    panel: ResearchMarketPanel,
    multi_seed_placebo: dict[str, Any],
    broker_profile: str = "ZERODHA",
) -> dict[str, Any]:
    """Phase E2.3 — Test all 11 high-payoff swing catalyst hypotheses (1..5D CNC, strict PIT timestamps)."""
    ledger = ensure_global_ledger_and_backfill_trials(session)
    disc_start = ledger.discovery_start_date
    disc_end = ledger.discovery_end_date
    ev = load_pit_catalyst_lookup(
        session, allowed_symbols=set(panel.symbols.keys()), start_date=disc_start, end_date=disc_end
    )
    ind = PrecomputedIndicators(panel)

    # Pre-build date sequence for breadth recovery lookback
    td_list = [d for d in panel.trading_dates if disc_start <= d <= disc_end]
    td_pos = {d: i for i, d in enumerate(td_list)}

    # Build signal maps for all 11 required catalyst hypotheses (strictly causal at T close!)
    sig_maps: dict[str, dict[date, list[tuple[str, float]]]] = {k: {} for k in (
        "CAT01_PROMOTER_BUY_CLUSTER",
        "CAT02_EARNINGS_ACCEL_XBRL",
        "CAT03_EARNINGS_SURPRISE_MKT",
        "CAT04_MAJOR_ORDER_WIN",
        "CAT05_EVENT_COND_MOMENTUM",
        "CAT06_VOL_SURGE_AFTER_FILING",
        "CAT07_DELIV_EXP_FRESH_BREAKOUT",
        "CAT08_RS_RECOVERY_AFTER_MKT_SELL",
        "CAT09_BREADTH_WASHOUT_RECOVERY",
        "CAT10_SECTOR_LEADER_MKT_RECOVERY",
        "CAT11_POS_EVENT_PRICE_VOL_COMBO",
    )}

    # Standalone parent signals for CAT11 comparison
    parent_price_vol_10d: dict[date, list[tuple[str, float]]] = {}

    for sym, ser in panel.symbols.items():
        n = len(ser.dates)
        e20 = ind.ema20[sym]
        e200 = ind.ema200[sym]
        md20 = ind.med_deliv20[sym]
        for i in range(25, n):
            td = ser.dates[i]
            if td < disc_start or td > disc_end:
                continue
            cl = ser.close[i]
            hi = ser.high[i]
            lo = ser.low[i]
            prev_cl = ser.close[i - 1]
            if prev_cl <= 0 or cl <= 0:
                continue
            ret1 = (cl / prev_cl) - 1.0
            rvol = (ser.volume[i] / ser.adv20_vol[i]) if ser.adv20_vol[i] > 0 else 0.0
            rng = max(1e-6, hi - lo)
            close_pos = (cl - lo) / rng
            dp = ser.delivery_pct[i]
            mp = md20[i]
            deliv_ratio = (dp / mp) if (dp is not None and mp is not None and mp > 0) else 0.0
            nr5 = ind.nifty_ret5.get(td)
            nr20 = ind.nifty_ret20.get(td)
            r5 = (cl / ser.close[i - 5]) - 1.0 if ser.close[i - 5] > 0 else 0.0
            r20 = (cl / ser.close[i - 20]) - 1.0 if ser.close[i - 20] > 0 else 0.0

            # 1. Promoter Open-Market Buying Cluster (>=2 buys in 21 cal days)
            if (sym, td) in ev.promoter_cluster_set:
                sig_maps["CAT01_PROMOTER_BUY_CLUSTER"].setdefault(td, []).append((sym, 10.0 + rvol))

            # 2. Earnings Acceleration (verified XBRL PROXY_POSITIVE_GROWTH)
            if (sym, td) in ev.xbrl_pos_growth_set:
                sig_maps["CAT02_EARNINGS_ACCEL_XBRL"].setdefault(td, []).append((sym, 5.0 + ret1 * 100.0 + rvol))

            # 3. Earnings-day market-implied surprise (+3% move, RVol>=1.8x, close in top 30% of day range)
            if (sym, td) in ev.results_any_set and ret1 >= 0.03 and rvol >= 1.8 and close_pos >= 0.70:
                sig_maps["CAT03_EARNINGS_SURPRISE_MKT"].setdefault(td, []).append((sym, ret1 * 100.0 + rvol))

            # 4. Official major order / contract wins
            if (sym, td) in ev.order_win_set:
                sig_maps["CAT04_MAJOR_ORDER_WIN"].setdefault(td, []).append((sym, 5.0 + ret1 * 100.0 + rvol))

            # 5. Corporate-event-conditioned momentum (positive official catalyst + 20D RS vs Nifty >= 5%)
            if (sym, td) in ev.positive_official_set and nr20 is not None and (r20 - nr20) >= 0.05 and cl > e20[i]:
                sig_maps["CAT05_EVENT_COND_MOMENTUM"].setdefault(td, []).append((sym, (r20 - nr20) * 100.0 + rvol))

            # 6. Volume expansion following verified official announcements (RVol>=2.0x + close >= +1.5%)
            if (sym, td) in ev.any_official_announcement_set and rvol >= 2.0 and ret1 >= 0.015:
                sig_maps["CAT06_VOL_SURGE_AFTER_FILING"].setdefault(td, []).append((sym, ret1 * 100.0 + rvol))

            # 7. Delivery expansion (>=1.5x) around fresh 20D breakout
            prior20_hi = max(ser.high[i - 20 : i])
            if cl > prior20_hi and deliv_ratio >= 1.5 and rvol >= 1.5:
                sig_maps["CAT07_DELIV_EXP_FRESH_BREAKOUT"].setdefault(td, []).append((sym, deliv_ratio + rvol))

            # 8. Relative-strength recovery after broad market selling (Nifty 5D <= -1.5%, stock > 20EMA & RS_5D >= +3%)
            if nr5 is not None and nr5 <= -0.015 and (r5 - nr5) >= 0.03 and cl > e20[i]:
                sig_maps["CAT08_RS_RECOVERY_AFTER_MKT_SELL"].setdefault(td, []).append((sym, (r5 - nr5) * 100.0))

            # 9. Breadth-washout recovery (breadth dropped < 30% in trailing 3 sessions & turning UP today, stock > 200 EMA)
            p_i = td_pos.get(td)
            if i >= 100 and p_i is not None and p_i >= 3 and cl > e200[i]:
                b_now = panel.breadth_above_ema20.get(td, 0.5)
                b_prev = panel.breadth_above_ema20.get(td_list[p_i - 1], 0.5)
                b_min3 = min(panel.breadth_above_ema20.get(td_list[p_i - k], 0.5) for k in (1, 2, 3))
                if b_min3 < 0.30 and b_now > b_prev + 0.01:
                    sig_maps["CAT09_BREADTH_WASHOUT_RECOVERY"].setdefault(td, []).append((sym, (r5 - (nr5 or 0.0)) * 100.0 + 5.0))

            # 10. Sector-leading stocks during market recovery (Nifty 3D > +0.5% after negative 10D, top-3 sector, stock > sector)
            if p_i is not None and p_i >= 10:
                nc_0 = panel.nifty_close.get(td)
                nc_3 = panel.nifty_close.get(td_list[p_i - 3])
                nc_10 = panel.nifty_close.get(td_list[p_i - 10])
                top3 = ind.top3_sectors_by_date.get(td) or set()
                sec_r = ind.sector_ret20.get((td, ser.sector_bucket))
                if nc_0 and nc_3 and nc_10 and (nc_0 / nc_3 - 1.0) >= 0.005 and (nc_3 / nc_10 - 1.0) < 0.0:
                    if ser.sector_bucket in top3 and sec_r is not None and r20 > sec_r and cl > e20[i]:
                        sig_maps["CAT10_SECTOR_LEADER_MKT_RECOVERY"].setdefault(td, []).append((sym, (r20 - sec_r) * 100.0))

            # 11. Positive official event + fresh 10D high price/volume confirmation (plus standalone parent)
            prior10_hi = max(ser.high[i - 10 : i])
            if cl > prior10_hi and rvol >= 1.5:
                parent_price_vol_10d.setdefault(td, []).append((sym, ret1 * 100.0 + rvol))
                if (sym, td) in ev.positive_official_set:
                    sig_maps["CAT11_POS_EVENT_PRICE_VOL_COMBO"].setdefault(td, []).append((sym, ret1 * 100.0 + rvol + 5.0))

    specs = [
        ("CAT01_PROMOTER_BUY_CLUSTER", "Promoter Open-Market Buying Cluster (>=2 Buys in 15 Sessions)", "Clustered insider/promoter open-market purchases signal strong internal valuation conviction over 1-5D.", "Verified promoter_open_market_purchase/increase cluster (>=2 filings in 21 cal days) at PIT reaction date."),
        ("CAT02_EARNINGS_ACCEL_XBRL", "Earnings Acceleration (Verified XBRL Positive Growth)", "Official quarterly/annual results showing verified positive growth drive post-earnings 1-5D drift.", "StockEventRecord proxy_surprise_tier == PROXY_POSITIVE_GROWTH at PIT reaction_session_date."),
        ("CAT03_EARNINGS_SURPRISE_MKT", "Earnings-Day Market-Implied Surprise (+3%, RVol>=1.8x, Top 30% Close)", "Strong institutional revaluation on results day continues over T+1..T+5.", "Official results filing + >=+3% close + RVol>=1.8x + close in upper 30% of day range."),
        ("CAT04_MAJOR_ORDER_WIN", "Official Major Order / Contract Award Win", "Verified NSE order/LoA/contract filings expand forward revenue visibility and trigger swing rerating.", "Verified NSE order/contract/LoA announcement at PIT reaction_session_date."),
        ("CAT05_EVENT_COND_MOMENTUM", "Corporate-Event-Conditioned Momentum (Pos Catalyst + 20D RS>=5%)", "Positive official catalysts occurring in already leading stocks outperform stale laggards.", "Verified positive official catalyst + RS vs Nifty 20D >= +5% + close > 20 EMA."),
        ("CAT06_VOL_SURGE_AFTER_FILING", "Volume Surge Following Verified Official Filing (RVol>=2x, +1.5%)", "High institutional turnover immediately following official corporate filings indicates material surprise.", "Any verified official NSE filing + RVol >= 2.0x + close >= +1.5%."),
        ("CAT07_DELIV_EXP_FRESH_BREAKOUT", "Delivery Expansion (>=1.5x) Around Fresh 20D Breakout", "Cash delivery participation confirms genuine absorption rather than intraday breakout noise.", "Close > prior 20D high + Delivery Ratio >= 1.5x + RVol >= 1.5x."),
        ("CAT08_RS_RECOVERY_AFTER_MKT_SELL", "Relative-Strength Resilience During Broad Market Selling", "Stocks resisting a >=1.5% 5D Nifty pullback while holding above 20 EMA lead the rebound.", "Nifty 5D <= -1.5% + stock RS vs Nifty 5D >= +3% + close > 20 EMA."),
        ("CAT09_BREADTH_WASHOUT_RECOVERY", "Market Breadth Washout Recovery (<30% Turning Up, >200 EMA)", "Entering as extreme breadth washout begins turning upward avoids catching falling knives while capturing rebound.", "Trailing 3D min breadth < 30% + breadth[T] > breadth[T-1]+1% + close > 200 EMA."),
        ("CAT10_SECTOR_LEADER_MKT_RECOVERY", "Top-3 Sector Leaders During Market Recovery", "When Nifty rebounds off a 10D pullback, leaders inside the top-3 sectors capture highest swing flow.", "Nifty 3D >= +0.5% after negative prior 7D + Top-3 20D sector + stock > sector 20D + close > 20 EMA."),
        ("CAT11_POS_EVENT_PRICE_VOL_COMBO", "Positive Official Event + 10D High Breakout + RVol>=1.5x Combo", "Combines verified fundamental catalyst with price/volume confirmation (benchmarked vs standalone price/vol parent).", "Verified positive official catalyst + close > prior 10D high + RVol >= 1.5x."),
    ]

    # Run standalone price/vol parent first so CAT11 has exact incremental delta
    parent_res = _run_and_persist_e2_experiment(
        session, panel=panel, multi_seed_placebo=multi_seed_placebo,
        signals=parent_price_vol_10d,
        experiment_kind="E2_HIGH_PAYOFF_CATALYST",
        strategy_family="E2_CATALYST_PARENT",
        code_key="CAT_PARENT_PRICE_VOL_10D",
        title=f"[E2.3 Parent] Standalone 10D Breakout + RVol>=1.5x (5D {broker_profile.upper()})",
        hypothesis_text="Standalone price/volume breakout baseline to measure incremental value of official positive catalysts in CAT11.",
        economic_rationale="Controlled parent ablation.",
        entry_spec={"rule": "close > prior 10D high & RVol >= 1.5x; fill T+1 open"},
        exit_spec={"max_hold_sessions": 5, "stop_pct": 4.0, "target_pct": 6.5, "settlement": "CNC_DELIVERY"},
        broker_profile=broker_profile, hold_days=5, stop_pct=4.0, target_pct=6.5,
    )

    catalyst_rows: list[dict[str, Any]] = []
    for code, label, hyp, rule in specs:
        res = _run_and_persist_e2_experiment(
            session, panel=panel, multi_seed_placebo=multi_seed_placebo,
            signals=sig_maps[code],
            experiment_kind="E2_HIGH_PAYOFF_CATALYST",
            strategy_family="E2_HIGH_PAYOFF_CATALYST",
            code_key=code,
            title=f"[E2.3 Catalyst] {label} (5D {broker_profile.upper()})",
            hypothesis_text=hyp,
            economic_rationale=f"High-payoff 1-5D CNC swing catalyst test ({ev.exact_ist_pct}% EXACT_IST_TIMESTAMP coverage).",
            entry_spec={"catalyst_code": code, "rule": rule, "fill": "T+1 open"},
            exit_spec={"max_hold_sessions": 5, "stop_pct": 4.0, "target_pct": 6.5, "settlement": "CNC_DELIVERY"},
            broker_profile=broker_profile, hold_days=5, stop_pct=4.0, target_pct=6.5,
            parent_experiment_id=parent_res["experiment_id"] if code == "CAT11_POS_EVENT_PRICE_VOL_COMBO" else None,
            extra_metrics={"raw_signal_days": len(sig_maps[code]), "raw_signal_events": sum(len(v) for v in sig_maps[code].values())},
        )
        if code == "CAT11_POS_EVENT_PRICE_VOL_COMBO" and parent_res.get("net_expectancy_pct") is not None:
            res["incremental_net_vs_price_vol_parent_pct"] = round(
                float(res["net_expectancy_pct"] or 0.0) - float(parent_res["net_expectancy_pct"] or 0.0), 4
            )
        catalyst_rows.append(res)

    catalyst_rows.sort(
        key=lambda r: float(r.get("excess_vs_placebo_net_pct") if r.get("excess_vs_placebo_net_pct") is not None else -999.0),
        reverse=True,
    )
    return {
        "canonical_profile": SWING_CANONICAL_PROFILE,
        "broker_profile": broker_profile.upper(),
        "pit_event_provenance": {
            "total_discovery_events_scanned": ev.total_events_loaded,
            "exact_ist_timestamp_pct": ev.exact_ist_pct,
            "promoter_clusters_found": len(ev.promoter_cluster_set),
            "xbrl_positive_growth_events": len(ev.xbrl_pos_growth_set),
            "verified_order_win_events": len(ev.order_win_set),
            "positive_official_events": len(ev.positive_official_set),
        },
        "standalone_price_vol_parent": parent_res,
        "catalysts_tested": len(catalyst_rows),
        "rows": catalyst_rows,
    }


def run_e2_conditional_discovery_suite(
    session: Session,
    *,
    panel: ResearchMarketPanel,
    multi_seed_placebo: dict[str, Any],
    broker_profile: str = "ZERODHA",
) -> dict[str, Any]:
    """Phase E2.4 — Controlled conditional discovery strictly on the 5 prioritized E1 leads (no Cartesian spam!)."""
    ledger = ensure_global_ledger_and_backfill_trials(session)
    disc_start = ledger.discovery_start_date
    disc_end = ledger.discovery_end_date
    ind = PrecomputedIndicators(panel)
    ev = load_pit_catalyst_lookup(
        session, allowed_symbols=set(panel.symbols.keys()), start_date=disc_start, end_date=disc_end
    )
    vix_map = load_macro_series_map(session, series_code="INDIA_VIX", start_date=disc_start - timedelta(days=20), end_date=disc_end)
    store_15m = load_genuine_15m_discovery_store(
        session, allowed_symbols=set(panel.symbols.keys()), start_date=disc_start, end_date=disc_end
    )

    # Compute 5D rolling max VIX strictly causally
    vix_dates = sorted(vix_map.keys())
    vix_falling: dict[date, bool] = {}
    for i, d in enumerate(vix_dates):
        if i >= 5:
            peak5 = max(vix_map[vix_dates[j]] for j in range(i - 5, i))
            vix_falling[d] = vix_map[d] < peak5 * 0.98
        else:
            vix_falling[d] = False

    # Look up existing Phase E1 standalone parent experiment IDs & net expectancy for exact incremental deltas
    leads = [
        "REGIME_BREADTH_WASHOUT_25",
        "CAL_TURN_OF_MONTH_SWING",
        "MOM_RET_20D",
        "RS_NIFTY_20D_OUTPERF",
        "COMP_5D_20D_RANGE",
    ]
    parent_signals = {
        fc: generate_feature_signals(ind, fc, start_date=disc_start, end_date=disc_end)
        for fc in leads
    }
    parent_baseline: dict[str, dict[str, Any]] = {}
    for fc in leads:
        p_exp = session.scalar(
            select(RfExperimentRegistry)
            .where(
                RfExperimentRegistry.experiment_kind == "STAGE1_SINGLE_SIGNAL",
                RfExperimentRegistry.broker_profile == broker_profile.upper(),
                RfExperimentRegistry.scope_category == "SWING_1_TO_5D",
                RfExperimentRegistry.config_json.contains(f'"{fc}"'),
            )
            .limit(1)
        )
        if p_exp is not None:
            parent_baseline[fc] = {
                "experiment_id": p_exp.experiment_id,
                "net_expectancy_pct": float(p_exp.net_expectancy_pct or 0.0),
                "excess_vs_placebo_net_pct": float(p_exp.excess_vs_placebo_net_pct or 0.0),
                "total_trades": int(p_exp.total_trades or 0),
            }
        else:
            # Compute baseline cleanly if missing
            pb = _run_and_persist_e2_experiment(
                session, panel=panel, multi_seed_placebo=multi_seed_placebo,
                signals=parent_signals[fc],
                experiment_kind="E2_CONDITIONAL_DISCOVERY",
                strategy_family="E2_CONDITIONAL_PARENT",
                code_key=f"PARENT_{fc}",
                title=f"[E2.4 Parent] {fc} Standalone (5D {broker_profile.upper()})",
                hypothesis_text=f"Standalone baseline for {fc}.",
                economic_rationale="Controlled parent reference.",
                entry_spec={"feature": fc}, exit_spec={"max_hold_sessions": 5},
                broker_profile=broker_profile, hold_days=5, stop_pct=None, target_pct=None,
            )
            parent_baseline[fc] = {
                "experiment_id": pb["experiment_id"],
                "net_expectancy_pct": float(pb["net_expectancy_pct"] or 0.0),
                "excess_vs_placebo_net_pct": float(pb["excess_vs_placebo_net_pct"] or 0.0),
                "total_trades": int(pb["total_trades"] or 0),
            }

    def _filter_sigs(base_sigs: dict[date, list[tuple[str, float]]], pred) -> dict[date, list[tuple[str, float]]]:
        out: dict[date, list[tuple[str, float]]] = {}
        for td, items in base_sigs.items():
            kept = []
            for sym, sc in items:
                ser = panel.symbols.get(sym)
                if ser is None or td not in ser.date_to_idx:
                    continue
                if pred(td, sym, ser, ser.date_to_idx[td]):
                    kept.append((sym, sc))
            if kept:
                out[td] = kept
        return out

    # Controlled, hypothesis-driven conditioning tests (18 focused experiments — zero Cartesian explosion!)
    cond_specs: list[tuple[str, str, str, str, Any]] = [
        # 1. REGIME_BREADTH_WASHOUT_25 conditioned on:
        ("REGIME_BREADTH_WASHOUT_25", "VIX_FALLING_STABILIZATION", "India VIX Falling From 5D Peak (Fear Peaking)",
         "Washout entries perform better once India VIX rolls over rather than during active volatility spikes.",
         lambda td, sym, ser, idx: bool(vix_falling.get(td, False))),
        ("REGIME_BREADTH_WASHOUT_25", "LARGE_MID_CAP_LIQUIDITY", "Large & Mid-Cap Only (Low Slippage Tier)",
         "Cutting 25 bps small-cap slippage during volatile washouts should preserve net bounce expectancy.",
         lambda td, sym, ser, idx: ser.liquidity_bucket[idx] in ("LARGE_CAP", "MID_CAP")),
        ("REGIME_BREADTH_WASHOUT_25", "RS_RESILIENT_TOP_SECTOR", "Top-3 Sector RS Leaders Inside Washout",
         "Relative-strength leaders in resilient sectors rebound sharpest out of market-wide breadth washouts.",
         lambda td, sym, ser, idx: ser.sector_bucket in (ind.top3_sectors_by_date.get(td) or set())),
        ("REGIME_BREADTH_WASHOUT_25", "DELIVERY_ABSORPTION_1_3X", "High Delivery Absorption (>= 1.3x 20D Median)",
         "Institutional cash accumulation during washouts separates true absorption from panic liquidation.",
         lambda td, sym, ser, idx: (ser.delivery_pct[idx] or 0.0) >= 1.3 * (ind.med_deliv20[sym][idx] or 999.0)),

        # 2. CAL_TURN_OF_MONTH_SWING conditioned on:
        ("CAL_TURN_OF_MONTH_SWING", "STRONG_UPTREND_REGIME", "Turn-of-Month Strictly in STRONG_UPTREND Regime",
         "Systematic month-end SIP/institutional inflows concentrate in equities when broad market trend is intact.",
         lambda td, sym, ser, idx: panel.nifty_regime.get(td) == "STRONG_UPTREND"),
        ("CAL_TURN_OF_MONTH_SWING", "LARGE_CAP_INSTITUTIONAL", "Turn-of-Month Large-Cap Institutional Flow Only",
         "Index & mutual-fund SIP deployments predominantly hit Large-Cap constituents (5 bps slippage).",
         lambda td, sym, ser, idx: ser.liquidity_bucket[idx] == "LARGE_CAP"),
        ("CAL_TURN_OF_MONTH_SWING", "NO_NEGATIVE_EVENT_SHIELD", "Turn-of-Month + Negative Official Event Shield",
         "Filtering out stocks with recent adverse official filings removes idiosyncratic blowups.",
         lambda td, sym, ser, idx: td not in ser.negative_event_dates),

        # 3. RS_NIFTY_20D_OUTPERF conditioned on:
        ("RS_NIFTY_20D_OUTPERF", "POST_WASHOUT_RECOVERY", "20D RS Leaders After Breadth Weakness (<45% Rebounding)",
         "Relative-strength leaders emerging immediately out of broad market weakness capture institutional rotation.",
         lambda td, sym, ser, idx: panel.breadth_above_ema20.get(td, 0.5) <= 0.45),
        ("RS_NIFTY_20D_OUTPERF", "VIX_CALM_BELOW_16", "20D RS Leaders When India VIX < 16",
         "Trend/RS continuation suffers fewer whipsaws in calm volatility regimes.",
         lambda td, sym, ser, idx: (vix_map.get(td) or 99.0) < 16.0),
        ("RS_NIFTY_20D_OUTPERF", "TOP3_SECTOR_PLUS_DELIV", "20D RS + Top-3 Sector + Delivery >= 1.25x",
         "Combining stock RS with sector leadership and cash delivery filters out low-conviction noise.",
         lambda td, sym, ser, idx: ser.sector_bucket in (ind.top3_sectors_by_date.get(td) or set()) and (ser.delivery_pct[idx] or 0.0) >= 1.25 * (ind.med_deliv20[sym][idx] or 999.0)),
        ("RS_NIFTY_20D_OUTPERF", "LARGE_CAP_ONLY", "20D RS Large-Cap Only (5 bps Slippage)",
         "Tests whether eliminating small/mid-cap slippage turns 20D RS positive net of Cost×2.",
         lambda td, sym, ser, idx: ser.liquidity_bucket[idx] == "LARGE_CAP"),
        ("RS_NIFTY_20D_OUTPERF", "POSITIVE_EVENT_CATALYST", "20D RS Backed by Verified Positive Official Event",
         "Fundamental catalyst backing existing 20D relative strength.",
         lambda td, sym, ser, idx: (sym, td) in ev.positive_official_set),

        # 4. MOM_RET_20D conditioned on:
        ("MOM_RET_20D", "LARGE_MID_CAP_AND_VIX_LT_17", "20D Momentum in Large/Mid-Cap + India VIX < 17",
         "Momentum continuation degrades under high VIX & small-cap friction.",
         lambda td, sym, ser, idx: ser.liquidity_bucket[idx] in ("LARGE_CAP", "MID_CAP") and (vix_map.get(td) or 99.0) < 17.0),
        ("MOM_RET_20D", "DELIVERY_BACKED_1_3X", "20D Momentum + Delivery Expansion >= 1.3x",
         "Cash-market delivery confirmation accompanying 20D trend.",
         lambda td, sym, ser, idx: (ser.delivery_pct[idx] or 0.0) >= 1.3 * (ind.med_deliv20[sym][idx] or 999.0)),

        # 5. COMP_5D_20D_RANGE conditioned on:
        ("COMP_5D_20D_RANGE", "STRONG_UPTREND_TOP3_SECTOR", "Range Compression in Strong Uptrend + Top-3 Sector",
         "Volatility coils resolve upward more reliably when aligned with market & sector leadership.",
         lambda td, sym, ser, idx: panel.nifty_regime.get(td) == "STRONG_UPTREND" and ser.sector_bucket in (ind.top3_sectors_by_date.get(td) or set())),
        ("COMP_5D_20D_RANGE", "DELIVERY_ABSORPTION_1_3X", "Range Compression + Delivery Expansion >= 1.3x",
         "Quiet price coil accompanied by expanding delivery percentage indicates quiet absorption.",
         lambda td, sym, ser, idx: (ser.delivery_pct[idx] or 0.0) >= 1.3 * (ind.med_deliv20[sym][idx] or 999.0)),
    ]

    cond_rows: list[dict[str, Any]] = []
    for lead_code, cond_tag, cond_label, hyp, pred in cond_specs:
        filtered = _filter_sigs(parent_signals[lead_code], pred)
        p_info = parent_baseline[lead_code]
        res = _run_and_persist_e2_experiment(
            session, panel=panel, multi_seed_placebo=multi_seed_placebo,
            signals=filtered,
            experiment_kind="E2_CONDITIONAL_DISCOVERY",
            strategy_family="E2_CONDITIONAL_DISCOVERY",
            code_key=f"COND_{lead_code}__{cond_tag}",
            title=f"[E2.4 Cond] {lead_code} | {cond_label} (5D {broker_profile.upper()})",
            hypothesis_text=hyp,
            economic_rationale=f"Controlled conditioning of E1 lead `{lead_code}` under `{cond_tag}`.",
            entry_spec={"parent_lead": lead_code, "condition": cond_tag, "label": cond_label, "fill": "T+1 open"},
            exit_spec={"max_hold_sessions": 5, "stop_pct": None, "target_pct": None, "settlement": "CNC_DELIVERY"},
            broker_profile=broker_profile, hold_days=5, stop_pct=None, target_pct=None,
            parent_experiment_id=p_info["experiment_id"],
            extra_metrics={"parent_lead": lead_code, "condition_tag": cond_tag},
        )
        inc_net = round(float(res["net_expectancy_pct"] or 0.0) - p_info["net_expectancy_pct"], 4)
        inc_exc = round(float(res["excess_vs_placebo_net_pct"] or 0.0) - p_info["excess_vs_placebo_net_pct"], 4)
        res["parent_lead"] = lead_code
        res["condition_tag"] = cond_tag
        res["parent_net_expectancy_pct"] = p_info["net_expectancy_pct"]
        res["incremental_net_vs_parent_pct"] = inc_net
        res["incremental_excess_vs_parent_pct"] = inc_exc
        cond_rows.append(res)

    # Also test genuine 15m VWAP (Variant B) and 15m ORH (Variant C) conditioning on top leads RS_NIFTY_20D_OUTPERF & REGIME_BREADTH_WASHOUT_25!
    intraday_cond_rows: list[dict[str, Any]] = []
    for lead_code in ("RS_NIFTY_20D_OUTPERF", "REGIME_BREADTH_WASHOUT_25"):
        p_info = parent_baseline[lead_code]
        for vcode, vtag in (("B", "INTRADAY_15M_VWAP_ACCEPT"), ("C", "INTRADAY_15M_ORH_BREAK")):
            sim = simulate_intraday_entry_variant(
                panel, ind, store_15m, parent_signals[lead_code],
                variant_code=vcode, broker_profile=broker_profile, max_hold_sessions=5, stop_pct=3.5, target_pct=5.5,
            )
            pl = score_strategy_against_placebo(
                gross_expectancy_pct=float(sim["metrics"]["gross_expectancy_pct"]),
                net_expectancy_pct=float(sim["metrics"]["net_expectancy_pct"]),
                trades=sim["trades"],
                multi_seed_dist=multi_seed_placebo,
                fallback_horizon=5,
            )
            intraday_cond_rows.append({
                "parent_lead": lead_code,
                "condition_tag": vtag,
                "variant_code": vcode,
                "pit_qualification": "PARTIAL_INTRADAY_15M_SUBSET",
                "total_candidates": sim["metrics"]["total_candidates"],
                "total_trades": sim["metrics"]["total_trades"],
                "fill_probability_pct": sim["metrics"]["fill_probability_pct"],
                "entry_price_diff_bps": sim["metrics"]["entry_price_diff_bps"],
                "net_expectancy_pct": sim["metrics"]["net_expectancy_pct"],
                "excess_vs_placebo_net_pct": pl["excess_vs_placebo_net_pct"],
                "parent_net_expectancy_pct": p_info["net_expectancy_pct"],
                "incremental_net_vs_parent_pct": round(float(sim["metrics"]["net_expectancy_pct"]) - p_info["net_expectancy_pct"], 4),
                "win_rate_pct": sim["metrics"]["win_rate_pct"],
                "max_drawdown_pct": sim["metrics"]["max_drawdown_pct"],
            })

    cond_rows.sort(
        key=lambda r: float(r.get("excess_vs_placebo_net_pct") if r.get("excess_vs_placebo_net_pct") is not None else -999.0),
        reverse=True,
    )
    return {
        "canonical_profile": SWING_CANONICAL_PROFILE,
        "broker_profile": broker_profile.upper(),
        "india_vix_discovery_sessions": len(vix_map),
        "parent_baselines": parent_baseline,
        "conditional_tests_count": len(cond_rows),
        "rows": cond_rows,
        "intraday_15m_conditioned_rows": intraday_cond_rows,
    }
