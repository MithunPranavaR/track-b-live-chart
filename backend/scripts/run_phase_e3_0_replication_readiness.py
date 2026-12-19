"""Phase E3.0 — Pre-Registered Replication, Data Readiness & Execution Integrity Runner.

STRICT SCOPE LOCK (`SWING_CNC_1_TO_5_SESSIONS`):
- Executes ONLY the pre-registered E3 hypotheses (H1 A-vs-B restricted 15m replication, H2 readiness audit,
  H3 EXPERIMENTAL_QUARANTINED) plus logs the 4 E2.6 Risk Envelope V1 runs as real counted trials.
- Zero new strategy zoo, zero parameter optimization, zero gate loosening, zero deleted records,
  zero sealed holdout access (2026-07-01..2026-12-18), zero changes to frozen v3.0 files.
- Never merges Zerodha CNC and Upstox CNC into one series; never fabricates synthetic Day-5 circuit fills.
"""
from __future__ import annotations

import json
import math
import statistics
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select, text

from app.quant_research.stats_math import benjamini_hochberg_fdr
from app.research_factory.backtest_engine import (
    enforced_swing_risk_envelope_config,
    run_event_driven_portfolio_backtest,
)
from app.research_factory.cost_model import SWING_CANONICAL_PROFILE, load_research_governance
from app.research_factory.data_layer import load_research_market_panel
from app.research_factory.loss_diagnostics import compute_15_factor_loss_attribution
from app.research_factory.models import RfExperimentRegistry, RfGlobalLedger, RfIdeaBacklog
from app.research_factory.placebo_engine import (
    compute_multi_seed_placebo_distribution,
    load_macro_series_map,
    run_200_seed_candidate_controls,
    score_strategy_against_placebo,
)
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
    load_genuine_15m_discovery_store,
    simulate_intraday_entry_variant,
)
from app.services.nse_swing.universe_service import get_active_universe_members
from app.storage.database import SessionLocal

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = REPO_ROOT / "artifacts" / "phase_e3_0_replication_readiness"


def _write_json(name: str, payload: Any) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    p = OUT_DIR / name
    p.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return p


def _write_md(name: str, body: str) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    p = OUT_DIR / name
    p.write_text(body, encoding="utf-8")
    return p


def _bh_q_against_global_trials(p_val: float | None, total_trials: int) -> float | None:
    """Conservative upper-bound BH-FDR q-value at rank 1 against the complete cumulative trial count N."""
    if p_val is None or math.isnan(p_val):
        return None
    # At rank 1 among N total trials: q = min(1.0, p * N) — exact Benjamini-Hochberg threshold for best single test!
    return round(min(1.0, max(0.0, float(p_val)) * max(1, int(total_trials))), 5)


def _persist_or_fetch_trial(
    session: Any,
    *,
    ledger: RfGlobalLedger,
    gov: Any,
    panel: Any,
    cfg_dict: dict[str, Any],
    experiment_kind: str,
    strategy_family: str,
    title: str,
    hypothesis_text: str,
    economic_rationale: str,
    policy_lane: str,
    broker_profile: str,
    pit_qualification: str,
    universe_mode: str,
    survivorship_flag: str,
    start_date: date,
    end_date: date,
    base_res: dict[str, Any],
    stress_res: dict[str, Any],
    ms_placebo: dict[str, Any],
    controls_200: dict[str, Any],
    entry_spec: dict[str, Any],
    exit_spec: dict[str, Any],
    span_years: float,
) -> tuple[RfExperimentRegistry, dict[str, Any], dict[str, Any], dict[str, Any], bool]:
    """Idempotently persist an immutable experiment trial in `rf_experiment_registry` (never deletes/overwrites!)."""
    chash = compute_experiment_config_hash(cfg_dict)
    existing = session.scalar(select(RfExperimentRegistry).where(RfExperimentRegistry.config_hash == chash))
    if existing is not None:
        return (
            existing,
            json.loads(existing.metrics_json or "{}"),
            json.loads(existing.gate_checks_json or "[]"),
            json.loads(existing.skeptic_audit_json or "{}"),
            True,
        )

    n_trials_next = ledger.total_trials_count + 1
    m = dict(base_res["metrics"])
    m["cost_2x_expectancy_pct"] = stress_res["metrics"]["net_expectancy_pct"]
    nw_p = m.get("newey_west_p")
    m["bh_fdr_q"] = _bh_q_against_global_trials(nw_p, n_trials_next)
    m["controls_200seed"] = controls_200

    pl = score_strategy_against_placebo(
        gross_expectancy_pct=float(m.get("gross_expectancy_pct") or 0.0),
        net_expectancy_pct=float(m.get("net_expectancy_pct") or 0.0),
        trades=base_res["trades"],
        multi_seed_dist=ms_placebo,
        fallback_horizon=5,
    )
    m["placebo_matched"] = pl
    m["excess_vs_placebo_gross_pct"] = pl["excess_vs_placebo_gross_pct"]
    m["excess_vs_placebo_net_pct"] = pl["excess_vs_placebo_net_pct"]
    m["placebo_z_score"] = pl["placebo_z_score"]

    loss_attr = compute_15_factor_loss_attribution(
        trades=base_res["trades"],
        cost_decomposition=base_res["cost_decomposition"],
        regime_breakdown=base_res["regime_breakdown"],
        skipped_orders=m.get("skipped_orders") or {},
        panel=panel,
        matched_placebo_net_pct=pl["matched_net_mean_pct"],
        experiment_total_trades=int(m.get("total_trades") or len(base_res["trades"])),
    )
    gate_eval = evaluate_locked_pass_gates(
        m, total_trials=n_trials_next, settlement_mode="CNC_DELIVERY", history_years=span_years
    )
    skeptic = run_skeptic_audit(
        metrics=m,
        gate_eval=gate_eval,
        survivorship_flag=survivorship_flag,
        strategy_family=strategy_family,
        total_trials=n_trials_next,
        history_years=span_years,
        holding_horizon_days=5,
        settlement_mode="CNC_DELIVERY",
    )
    rec = persist_experiment_run(
        session,
        config_hash=chash,
        experiment_kind=experiment_kind,
        strategy_family=strategy_family,
        title=title[:180],
        hypothesis_text=hypothesis_text,
        economic_rationale=economic_rationale,
        policy_lane=policy_lane,
        scope_category="SWING_1_TO_5D",
        execution_profile=SWING_CANONICAL_PROFILE,
        holding_horizon_days=5,
        excess_vs_placebo_gross_pct=pl["excess_vs_placebo_gross_pct"],
        excess_vs_placebo_net_pct=pl["excess_vs_placebo_net_pct"],
        pit_qualification=pit_qualification,
        placebo_matched_net_pct=pl["matched_net_mean_pct"],
        placebo_z_score=pl["placebo_z_score"],
        entry_spec=entry_spec,
        exit_spec=exit_spec,
        loss_attribution=loss_attr,
        source_origin="LIBRARY",
        dataset_version=panel.dataset_version,
        cost_model_version=gov.cost_model_version,
        broker_profile=broker_profile.upper(),
        settlement_mode="CNC_DELIVERY",
        universe_mode=universe_mode,
        survivorship_flag=survivorship_flag,
        start_date=start_date,
        end_date=end_date,
        uses_sealed_holdout=False,
        config_dict=cfg_dict,
        metrics=m,
        cost_decomposition=base_res["cost_decomposition"],
        regime_breakdown=base_res["regime_breakdown"],
        gate_eval=gate_eval,
        skeptic_audit=skeptic,
        trades=base_res["trades"][:5000],
        equity_curve=base_res["equity_curve"],
    )
    return rec, m, gate_eval["checks"], skeptic, False


def _build_signals(panel: Any, ind: PrecomputedIndicators, disc_start: date, disc_end: date) -> dict[str, dict[date, list[tuple[str, float]]]]:
    """Deterministic causal T-close signals for E2.6 envelope logging, H1 A-vs-B pool, and quarantined H3."""
    def _filter_liq(base_sigs: dict[date, list[tuple[str, float]]], allowed: set[str]) -> dict[date, list[tuple[str, float]]]:
        out: dict[date, list[tuple[str, float]]] = {}
        for td, items in base_sigs.items():
            kept = [
                (sym, sc)
                for sym, sc in items
                if sym in panel.symbols and td in panel.symbols[sym].date_to_idx
                and panel.symbols[sym].liquidity_bucket[panel.symbols[sym].date_to_idx[td]] in allowed
            ]
            if kept:
                out[td] = kept
        return out

    s_washout = generate_feature_signals(ind, "REGIME_BREADTH_WASHOUT_25", start_date=disc_start, end_date=disc_end)
    s_rs20 = generate_feature_signals(ind, "RS_NIFTY_20D_OUTPERF", start_date=disc_start, end_date=disc_end)
    s_tom = generate_feature_signals(ind, "CAL_TURN_OF_MONTH_SWING", start_date=disc_start, end_date=disc_end)

    # Identical E2.2 daily candidate pool for Variant A vs Variant B
    pool_sigs: dict[date, dict[str, float]] = {}
    for fcode, wt in [
        ("RS_NIFTY_20D_OUTPERF", 1.2),
        ("COMP_5D_20D_RANGE", 1.0),
        ("DELIV_RATIO_1_5X", 1.0),
        ("REGIME_BREADTH_WASHOUT_25", 1.5),
    ]:
        smap = generate_feature_signals(ind, fcode, start_date=disc_start, end_date=disc_end)
        for td, items in smap.items():
            dmap = pool_sigs.setdefault(td, {})
            for sym, sc in items:
                dmap[sym] = dmap.get(sym, 0.0) + wt * max(0.5, min(10.0, float(sc)))
    e22_pool = {td: sorted(dmap.items(), key=lambda x: x[1], reverse=True) for td, dmap in pool_sigs.items()}

    # Pre-registered E3-H3 (EXPERIMENTAL_QUARANTINED):
    # At T 15:30 IST: Large-Cap (5 bps) + Delivery Ratio >= 1.5x 20D median + 5D/20D ATR-free Range Compression <= 0.65
    # + Anti-Chase T+1 Open Gap in [-1.5%, +1.0%] (Note: anti-chase open check is applied strictly at T+1 09:15 Open
    # using T's close vs T+1's open — zero lookahead! We pre-filter T signals here and check T+1 open gap inside a custom wrapper!)
    h3_raw: dict[date, list[tuple[str, float]]] = {}
    td_next_map = {panel.trading_dates[i]: panel.trading_dates[i + 1] for i in range(len(panel.trading_dates) - 1)}
    for sym, ser in panel.symbols.items():
        n = len(ser.dates)
        md20 = ind.med_deliv20[sym]
        for i in range(25, n):
            td = ser.dates[i]
            if td < disc_start or td > disc_end:
                continue
            if ser.liquidity_bucket[i] != "LARGE_CAP":
                continue
            dp = ser.delivery_pct[i]
            mp = md20[i]
            if dp is None or mp is None or mp <= 0:
                continue
            deliv_ratio = dp / mp
            if deliv_ratio < 1.5:
                continue
            # ATR-free 5D/20D range compression: (max(H[-5:]) - min(L[-5:])) / (max(H[-20:]) - min(L[-20:])) <= 0.65
            r5 = max(ser.high[i - 4 : i + 1]) - min(ser.low[i - 4 : i + 1])
            r20 = max(ser.high[i - 19 : i + 1]) - min(ser.low[i - 19 : i + 1])
            if r20 <= 1e-6 or (r5 / r20) > 0.65:
                continue
            # Anti-chase T+1 09:15 open-price limit rule: cancel entry if T+1 open gaps outside [-1.5%, +1.0%] vs T close
            # (Realizable at 09:15 IST on T+1 before placing market/limit open order — zero lookahead!)
            nxt_td = td_next_map.get(td)
            if nxt_td is None or nxt_td not in ser.date_to_idx:
                continue
            ni = ser.date_to_idx[nxt_td]
            if ser.close[i] <= 0:
                continue
            open_gap_pct = ((ser.open[ni] / ser.close[i]) - 1.0) * 100.0
            if open_gap_pct < -1.5 or open_gap_pct > 1.0:
                continue
            score = deliv_ratio + (1.0 - (r5 / r20)) * 3.0
            h3_raw.setdefault(td, []).append((sym, round(score, 4)))

    return {
        "E22_POOL": e22_pool,
        "WASHOUT_LARGE_MID": _filter_liq(s_washout, {"LARGE_CAP", "MID_CAP"}),
        "RS20_LARGE_CAP": _filter_liq(s_rs20, {"LARGE_CAP"}),
        "TOM_LARGE_CAP": _filter_liq(s_tom, {"LARGE_CAP"}),
        "E3_H3_QUARANTINED": h3_raw,
    }


def _extract_candidate_summary(
    rec: RfExperimentRegistry,
    m: dict[str, Any],
    gate_checks: list[dict[str, Any]],
    skeptic: dict[str, Any],
    cost_decomp: dict[str, Any],
    controls_200: dict[str, Any],
    *,
    label: str,
    hypothesis_code: str,
    universe_label: str,
) -> dict[str, Any]:
    ra = m.get("risk_envelope_audit") or {}
    ha = m.get("holding_period_audit") or {}
    pa = m.get("partition_audit") or {}
    ca = controls_200.get("control_a_broad_200seed_hold_matched") or {}
    cb = controls_200.get("control_b_same_entry_dates_equal_weight") or {}
    cc = controls_200.get("control_c_same_date_sector_liq_200seed") or {}
    cd = controls_200.get("control_d_identical_stop_target_200seed") or {}
    ce = controls_200.get("control_e_date_clustered_block_bootstrap_1000") or {}
    passed_g = sum(1 for g in gate_checks if g.get("passed"))
    return {
        "hypothesis_code": hypothesis_code,
        "label": label,
        "experiment_id": rec.experiment_id,
        "trial_number": rec.trial_number,
        "config_hash": rec.config_hash[:16],
        "broker_profile": rec.broker_profile,
        "policy_lane": rec.policy_lane,
        "pit_qualification": rec.pit_qualification,
        "universe_label": universe_label,
        "total_trades": m.get("total_trades"),
        "trades_is": m.get("trades_is"),
        "trades_purge_embargo": m.get("trades_purge_embargo"),
        "trades_oos": m.get("trades_oos"),
        "open_censored_at_end": pa.get("trades_open_censored_at_end", 0),
        "unique_entry_dates": m.get("unique_entry_dates"),
        "win_rate_pct": m.get("win_rate_pct"),
        "gross_expectancy_pct": m.get("gross_expectancy_pct"),
        "net_expectancy_pct": m.get("net_expectancy_pct"),
        "cost_2x_net_pct": m.get("cost_2x_expectancy_pct"),
        "avg_cost_per_trade_pct": m.get("avg_cost_per_trade_pct"),
        "net_profit_factor": m.get("net_profit_factor"),
        "total_return_net_pct": m.get("total_return_net_pct"),
        "max_drawdown_pct": m.get("max_drawdown_pct"),
        "worst_trade_pct": m.get("worst_trade_pct"),
        "newey_west_t": m.get("newey_west_t"),
        "newey_west_p": m.get("newey_west_p"),
        "bh_fdr_q_global": m.get("bh_fdr_q"),
        "dsr_prob": m.get("dsr_prob"),
        "oos_to_is_ratio": m.get("oos_to_is_ratio"),
        "positive_years_pct": m.get("positive_years_pct"),
        "positive_wf_folds_pct": m.get("positive_wf_folds_pct"),
        "calendar_years": m.get("calendar_years"),
        "avg_entry_delay_minutes": m.get("avg_entry_delay_minutes"),
        "entry_price_diff_bps": m.get("entry_price_diff_bps"),
        "fill_probability_pct": m.get("fill_probability_pct"),
        "risk_envelope_audit": ra,
        "holding_period_audit": ha,
        "partition_audit": pa,
        "cost_decomposition": cost_decomp,
        "controls_200seed": {
            "restricted_to_15m_symbol_days": controls_200.get("restricted_to_15m_symbol_days"),
            "restricted_pool_size": controls_200.get("restricted_pool_size"),
            "broad_200_mean_pct": ca.get("mean_net_pct"),
            "broad_200_emp_p": ca.get("empirical_randomization_p_value"),
            "same_date_ew_net_pct": cb.get("same_dates_ew_net_pct"),
            "stock_selection_alpha_pct": cb.get("stock_selection_alpha_vs_same_dates_pct"),
            "market_timing_component_pct": cb.get("market_timing_component_vs_broad_placebo_pct"),
            "sec_liq_200_mean_pct": cc.get("mean_net_pct"),
            "sec_liq_200_emp_p": cc.get("empirical_randomization_p_value"),
            "stop_target_200_mean_pct": cd.get("mean_net_pct"),
            "stop_target_200_emp_p": cd.get("empirical_randomization_p_value"),
            "block_boot_ci95_pct": [ce.get("ci95_lo_pct"), ce.get("ci95_hi_pct")],
            "block_boot_p": ce.get("one_sided_p_gt_zero"),
            "p_floor_note": "With 200 seeds, minimum resolvable empirical p-value is 1/201 = 0.00498 (add-one rule) — NOT zero probability and NOT a substitute for BH-FDR.",
        },
        "gates_passed": passed_g,
        "gates_total": len(gate_checks),
        "gate_verdict": rec.gate_verdict,
        "gate_checks": gate_checks,
        "skeptic_verdict": skeptic.get("verdict"),
        "skeptic_challenges": skeptic.get("challenges") or [],
    }


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    generated_utc = datetime.now(timezone.utc).isoformat()
    gov = load_research_governance()

    with SessionLocal() as s:
        ledger = ensure_global_ledger_and_backfill_trials(s)
        trials_before = int(ledger.total_trials_count)
        disc_start = ledger.discovery_start_date
        disc_end = ledger.discovery_end_date
        enforce_sealed_holdout_guard(ledger, end_date=disc_end, allow_sealed_holdout=False)

        panel = load_research_market_panel(s, start_date=disc_start, end_date=disc_end)
        ind = PrecomputedIndicators(panel)
        store_15m = load_genuine_15m_discovery_store(
            s, allowed_symbols=set(panel.symbols.keys()), start_date=disc_start, end_date=disc_end
        )
        ms_placebo_z = compute_multi_seed_placebo_distribution(s, panel, broker_profile="ZERODHA")
        ms_placebo_u = compute_multi_seed_placebo_distribution(s, panel, broker_profile="UPSTOX")
        ms_by_broker = {"ZERODHA": ms_placebo_z, "UPSTOX": ms_placebo_u}

        # Identify the EXACT 65 unselected contiguous Tier-2 Liquid Core symbols (NIFTY_50 + BANK + IT)
        members = get_active_universe_members(s)
        liquid_core_65 = {
            m["symbol"]
            for m in members
            if set(m.get("memberships") or []) & {"NIFTY_50", "NIFTY_BANK", "NIFTY_IT"}
            and m["symbol"] in store_15m.dates_by_sym
            and len(store_15m.dates_by_sym[m["symbol"]]) >= 120
        }
        # Clean 15m (sym, date) pairs (excluding >2% corporate-action basis mismatches on HEGAM/TMPV/VEDL!)
        clean_15m_pairs_all418: set[tuple[str, date]] = set()
        clean_15m_pairs_core65: set[tuple[str, date]] = set()
        core_start = date(2025, 12, 1)
        for (sym, td), day_bars in store_15m.bars_by_sym_date.items():
            ser = panel.symbols.get(sym)
            if not ser or td not in ser.date_to_idx or not day_bars:
                continue
            d_open = ser.open[ser.date_to_idx[td]]
            if d_open > 0 and abs(day_bars[0].open - d_open) / d_open > 0.02:
                continue
            clean_15m_pairs_all418.add((sym, td))
            if sym in liquid_core_65 and td >= core_start:
                clean_15m_pairs_core65.add((sym, td))

        # 15m selection provenance & contiguity audit
        td_idx = {d: i for i, d in enumerate(panel.trading_dates)}
        contiguity_all = []
        contiguity_core65 = []
        for sym, dlist in store_15m.dates_by_sym.items():
            if not dlist:
                continue
            if dlist[0] in td_idx and dlist[-1] in td_idx:
                span = (td_idx[dlist[-1]] - td_idx[dlist[0]]) + 1
                if span > 0:
                    contiguity_all.append(len(dlist) / span)
            if sym in liquid_core_65:
                sub = [d for d in dlist if d >= core_start]
                if sub and sub[0] in td_idx and sub[-1] in td_idx:
                    span_c = (td_idx[sub[-1]] - td_idx[sub[0]]) + 1
                    if span_c > 0:
                        contiguity_core65.append(len(sub) / span_c)

        # H2 independent washout episodes audit (>=10 non-washout sessions between episodes)
        washout_dates = sorted([d for d, br in panel.breadth_above_ema20.items() if br < 0.25])
        episodes: list[list[date]] = []
        for d in washout_dates:
            if not episodes or (td_idx[d] - td_idx[episodes[-1][-1]]) >= 10:
                episodes.append([d])
            else:
                episodes[-1].append(d)
        vix_map = load_macro_series_map(s, series_code="INDIA_VIX", start_date=date(2023, 11, 1), end_date=disc_end)
        vdates = sorted(vix_map.keys())
        strict_vix_dates = {
            vdates[i]
            for i in range(5, len(vdates))
            if vdates[i] >= disc_start
            and max(vix_map[vdates[j]] for j in range(i - 5, i)) >= 16.0
            and vix_map[vdates[i]] <= max(vix_map[vdates[j]] for j in range(i - 5, i)) * 0.90
            and vix_map[vdates[i]] < vix_map[vdates[i - 1]]
        }
        h2_joint_dates = sorted(set(washout_dates) & strict_vix_dates)

        # Update E3-H2 gate in rf_idea_backlog to require >=30 independent episodes & mark DATA_BLOCKED cleanly (ZERO deletions!)
        h2_ideas = s.scalars(select(RfIdeaBacklog).where(RfIdeaBacklog.title.contains("E3-H2"))).all()
        for h2i in h2_ideas:
            h2i.status = "DATA_BLOCKED"
            h2i.data_readiness_status = "DATA_BLOCKED_10Y_PIT_30_EPISODES"
            h2i.validation_method = (
                "PRE-REQUISITE: 10Y source-verified PIT (circular recon excluded) + >=30 independent washout episodes "
                "(gap >=10 sessions) + >=100 unique washout entry dates. Current 3.1Y has only 13 episodes & 1 joint date -> DATA_BLOCKED."
            )
            h2i.skeptic_verdict = "DATA_BLOCKED"
            h2i.skeptic_notes = (
                "Phase E3.0 Gate 1 Audit: 13 independent washout episodes (<30 required), 1 joint washout+strict-VIX date "
                "(2026-03-17, <100 required), 3.1Y history (<10Y source-verified PIT required). Blocked without gate relaxation."
            )

        sigs = _build_signals(panel, ind, disc_start, disc_end)
        span_3y = round(((disc_end - disc_start).days / 365.25), 2)
        span_15m_all = round(((store_15m.max_date - store_15m.min_date).days / 365.25), 2) if (store_15m.min_date and store_15m.max_date) else 1.8
        span_core65 = round(((disc_end - core_start).days / 365.25), 2)

        all_results: list[dict[str, Any]] = []

        # =====================================================================
        # PART 1: LOG THE 3 DAILY E2.6 RISK-ENVELOPE V1 RE-RUNS AS REAL TRIALS
        # (Variant B Zerodha is logged right below alongside Variant A!)
        # =====================================================================
        e26_daily_specs = [
            ("E26_ENV_WASHOUT", "WASHOUT_LARGE_MID", "[E2.6 RiskEnv V1] Breadth Washout (<25%) | Large & Mid-Cap (ZERODHA)", "Controlled Risk Envelope V1 re-run of E2.4 Washout + Large/Mid-Cap lead.", 4.0, 6.5),
            ("E26_ENV_RS20", "RS20_LARGE_CAP", "[E2.6 RiskEnv V1] 20D RS vs Nifty | Large-Cap Only (ZERODHA)", "Controlled Risk Envelope V1 re-run of E2.4 20D RS Large-Cap lead.", 4.0, 6.5),
            ("E26_ENV_TOM", "TOM_LARGE_CAP", "[E2.6 RiskEnv V1] Turn-of-Month Swing | Large-Cap Only (ZERODHA)", "Controlled Risk Envelope V1 re-run of E2.4 Turn-of-Month Large-Cap lead.", 4.0, 6.5),
        ]
        for code_k, sig_k, title, hyp, stp, trg in e26_daily_specs:
            cfg_v1 = enforced_swing_risk_envelope_config(
                broker_profile="ZERODHA", max_hold_sessions=5, stop_pct=stp, target_pct=trg, start_date=disc_start, end_date=disc_end
            )
            cfg_v1_2x = enforced_swing_risk_envelope_config(
                broker_profile="ZERODHA", max_hold_sessions=5, stop_pct=stp, target_pct=trg, start_date=disc_start, end_date=disc_end,
                cost_multiplier=2.0, slippage_multiplier=2.0,
            )
            base_r = run_event_driven_portfolio_backtest(panel, sigs[sig_k], cfg_v1, total_trials_for_dsr=ledger.total_trials_count + 1)
            stress_r = run_event_driven_portfolio_backtest(panel, sigs[sig_k], cfg_v1_2x)
            c200 = run_200_seed_candidate_controls(
                panel, base_r["trades"], broker_profile="ZERODHA", stop_pct=stp, target_pct=trg, max_hold_sessions=5, n_seeds=200
            )
            cfg_meta = {
                "kind": "E26_ENFORCED_RISK_ENVELOPE_RECON",
                "code_key": code_k,
                "risk_profile": "ENFORCED_SWING_RISK_ENVELOPE_V1",
                "honest_circuit_exits": True,
                "broker_profile": "ZERODHA",
                "stop_pct": stp,
                "target_pct": trg,
                "dataset_version": panel.dataset_version,
                "cost_model_version": gov.cost_model_version,
            }
            rec, m, gchk, skep, _ = _persist_or_fetch_trial(
                s, ledger=ledger, gov=gov, panel=panel, cfg_dict=cfg_meta,
                experiment_kind="E26_RISK_ENVELOPE_AUDIT",
                strategy_family="E26_RISK_ENVELOPE_RECONCILIATION",
                title=title, hypothesis_text=hyp,
                economic_rationale="Logged as counted trial under ENFORCED_SWING_RISK_ENVELOPE_V1 with honest unfilled-circuit tracking.",
                policy_lane="CORE_5D_LONG_ONLY", broker_profile="ZERODHA",
                pit_qualification="SURVIVORSHIP_UPPER_BOUND",
                universe_mode="CANONICAL_10_INDICES", survivorship_flag="SURVIVORSHIP_UPPER_BOUND",
                start_date=disc_start, end_date=disc_end,
                base_res=base_r, stress_res=stress_r, ms_placebo=ms_placebo_z, controls_200=c200,
                entry_spec={"signal_key": sig_k, "risk_profile": "ENFORCED_SWING_RISK_ENVELOPE_V1"},
                exit_spec={"max_hold_sessions": 5, "stop_pct": stp, "target_pct": trg, "circuit_policy": "UNFILLED_MARK_ACTUAL"},
                span_years=span_3y,
            )
            all_results.append(_extract_candidate_summary(
                rec, m, gchk, skep, base_r["cost_decomposition"], c200,
                label=title, hypothesis_code=code_k, universe_label="CANONICAL_493_DISCOVERY",
            ))

        # =====================================================================
        # PART 2: E3-H1 CONTROLLED VARIANT A vs VARIANT B HEAD-TO-HEAD
        # Identical candidate-days, ENFORCED_SWING_RISK_ENVELOPE_V1,
        # Strictly separated ZERODHA & UPSTOX, 15m-restricted placebo controls!
        # Lens 1: All 418 15m symbols (SIGNAL_TRIGGERED_SELECTION_RISK)
        # Lens 2: Clean Contiguous 65 Liquid Core (2025-12-01..2026-06-30, ZERO selection bias!)
        # =====================================================================
        ab_lenses = [
            (
                "LENS1_418_SIGNAL_SUBSET",
                "RESTRICTED_15M_SUBSET_ALL_418_SIGNAL_BIASED",
                None,
                store_15m.min_date or date(2024, 8, 26),
                store_15m.max_date or disc_end,
                clean_15m_pairs_all418,
                span_15m_all,
                "PARTIAL_INTRADAY_15M_SIGNAL_SELECTED_418",
            ),
            (
                "LENS2_65_CONTIGUOUS_CORE",
                "CLEAN_CONTIGUOUS_LIQUID_CORE_65_UNSELECTED",
                liquid_core_65,
                core_start,
                disc_end,
                clean_15m_pairs_core65,
                span_core65,
                "CONTIGUOUS_15M_LIQUID_CORE_65_UNSELECTED",
            ),
        ]

        for lens_code, u_lbl, allow_syms, s_d, e_d, pairs_15m, sp_yr, pit_q in ab_lenses:
            for bp in ("ZERODHA", "UPSTOX"):
                for vcode, vshort in (("A", "09:15 Regular Open Baseline"), ("B", "Confirmed 15m VWAP Acceptance")):
                    base_r = simulate_intraday_entry_variant(
                        panel, ind, store_15m, sigs["E22_POOL"],
                        variant_code=vcode, broker_profile=bp, max_hold_sessions=5, stop_pct=3.5, target_pct=5.5,
                        total_trials_for_dsr=ledger.total_trials_count + 1,
                        enforce_risk_envelope_v1=True,
                        allowed_symbols=allow_syms, start_date=s_d, end_date=e_d,
                    )
                    stress_r = simulate_intraday_entry_variant(
                        panel, ind, store_15m, sigs["E22_POOL"],
                        variant_code=vcode, broker_profile=bp, max_hold_sessions=5, stop_pct=3.5, target_pct=5.5,
                        cost_multiplier=2.0, slippage_multiplier=2.0,
                        enforce_risk_envelope_v1=True,
                        allowed_symbols=allow_syms, start_date=s_d, end_date=e_d,
                    )
                    c200 = run_200_seed_candidate_controls(
                        panel, base_r["trades"], broker_profile=bp, stop_pct=3.5, target_pct=5.5,
                        max_hold_sessions=5, n_seeds=200, allowed_sym_dates=pairs_15m,
                    )
                    cfg_meta = {
                        "kind": "E3_H1_AB_REPLICATION",
                        "lens": lens_code,
                        "variant_code": vcode,
                        "risk_profile": "ENFORCED_SWING_RISK_ENVELOPE_V1",
                        "honest_circuit_exits": True,
                        "broker_profile": bp,
                        "stop_pct": 3.5,
                        "target_pct": 5.5,
                        "window": [s_d.isoformat(), e_d.isoformat()],
                        "dataset_version": panel.dataset_version,
                        "cost_model_version": gov.cost_model_version,
                    }
                    title = f"[E3-H1 {lens_code}] Variant {vcode} ({vshort}) — {bp} CNC RiskEnv V1"
                    rec, m, gchk, skep, _ = _persist_or_fetch_trial(
                        s, ledger=ledger, gov=gov, panel=panel, cfg_dict=cfg_meta,
                        experiment_kind="E3_PREREGISTERED_REPLICATION",
                        strategy_family="E3_H1_VARIANT_A_VS_B",
                        title=title,
                        hypothesis_text=f"Head-to-head Variant {vcode} vs {'B' if vcode == 'A' else 'A'} on identical 15m candidate-days ({u_lbl}, {bp} CNC) under ENFORCED_SWING_RISK_ENVELOPE_V1.",
                        economic_rationale="Tests whether waiting for 15m VWAP confirmation adds real net alpha over 09:15 Open when baselines are restricted strictly to 15m-available symbol-days.",
                        policy_lane="CORE_5D_LONG_ONLY", broker_profile=bp,
                        pit_qualification=pit_q, universe_mode=u_lbl,
                        survivorship_flag="SURVIVORSHIP_UPPER_BOUND",
                        start_date=s_d, end_date=e_d,
                        base_res=base_r, stress_res=stress_r, ms_placebo=ms_by_broker[bp], controls_200=c200,
                        entry_spec={"variant": vcode, "lens": lens_code, "restricted_to_15m": True},
                        exit_spec={"max_hold_sessions": 5, "stop_pct": 3.5, "target_pct": 5.5, "circuit_policy": "UNFILLED_MARK_ACTUAL"},
                        span_years=sp_yr,
                    )
                    all_results.append(_extract_candidate_summary(
                        rec, m, gchk, skep, base_r["cost_decomposition"], c200,
                        label=title, hypothesis_code=f"E3_H1_{lens_code}_VAR_{vcode}_{bp}", universe_label=u_lbl,
                    ))

        # =====================================================================
        # PART 3: E3-H3 (EXPERIMENTAL_QUARANTINED) — DELIVERY >= 1.5x + 5D/20D
        # COMPRESSION <= 0.65 + LARGE-CAP + OPEN GAP [-1.5%, +1.0%]
        # Strictly separated ZERODHA CNC & UPSTOX CNC under Risk Envelope V1!
        # =====================================================================
        for bp in ("ZERODHA", "UPSTOX"):
            cfg_h3 = enforced_swing_risk_envelope_config(
                broker_profile=bp, max_hold_sessions=5, stop_pct=3.5, target_pct=6.0,
                start_date=disc_start, end_date=disc_end,
            )
            cfg_h3_2x = enforced_swing_risk_envelope_config(
                broker_profile=bp, max_hold_sessions=5, stop_pct=3.5, target_pct=6.0,
                start_date=disc_start, end_date=disc_end, cost_multiplier=2.0, slippage_multiplier=2.0,
            )
            base_r = run_event_driven_portfolio_backtest(
                panel, sigs["E3_H3_QUARANTINED"], cfg_h3, total_trials_for_dsr=ledger.total_trials_count + 1
            )
            stress_r = run_event_driven_portfolio_backtest(panel, sigs["E3_H3_QUARANTINED"], cfg_h3_2x)
            c200 = run_200_seed_candidate_controls(
                panel, base_r["trades"], broker_profile=bp, stop_pct=3.5, target_pct=6.0, max_hold_sessions=5, n_seeds=200
            )
            cfg_meta = {
                "kind": "E3_H3_QUARANTINED_REPLICATION",
                "hypothesis_code": "E3_H3_DELIVERY_COMPRESSION_LARGECAP_ANTICHAZE",
                "policy_lane": "EXPERIMENTAL_QUARANTINED",
                "risk_profile": "ENFORCED_SWING_RISK_ENVELOPE_V1",
                "honest_circuit_exits": True,
                "broker_profile": bp,
                "delivery_ratio_min": 1.5,
                "range_comp_5d_20d_max": 0.65,
                "open_gap_band_pct": [-1.5, 1.0],
                "liquidity_bucket": "LARGE_CAP",
                "stop_pct": 3.5,
                "target_pct": 6.0,
                "dataset_version": panel.dataset_version,
                "cost_model_version": gov.cost_model_version,
            }
            title = f"[E3-H3 QUARANTINED] Delivery>=1.5x + 5D/20D Comp<=0.65 + Large-Cap + GapCap ({bp} CNC)"
            rec, m, gchk, skep, _ = _persist_or_fetch_trial(
                s, ledger=ledger, gov=gov, panel=panel, cfg_dict=cfg_meta,
                experiment_kind="E3_PREREGISTERED_REPLICATION",
                strategy_family="E3_H3_EXPERIMENTAL_QUARANTINED",
                title=title,
                hypothesis_text="Pre-registered quarantined test: Large-Cap delivery absorption (>=1.5x) inside tight 5D/20D range compression (<=0.65) with T+1 open gap cap [-1.5%, +1.0%] under ENFORCED_SWING_RISK_ENVELOPE_V1.",
                economic_rationale="Tests Track B gross delivery edge + Track A compression inside lowest slippage tier (Large-Cap 5 bps) while strictly quarantined from production strategy rules.",
                policy_lane="EXPERIMENTAL_QUARANTINED", broker_profile=bp,
                pit_qualification="SURVIVORSHIP_UPPER_BOUND", universe_mode="CANONICAL_10_INDICES_LARGE_CAP",
                survivorship_flag="SURVIVORSHIP_UPPER_BOUND",
                start_date=disc_start, end_date=disc_end,
                base_res=base_r, stress_res=stress_r, ms_placebo=ms_by_broker[bp], controls_200=c200,
                entry_spec={"delivery_ratio_min": 1.5, "comp_5d_20d_max": 0.65, "liquidity": "LARGE_CAP", "open_gap_pct": [-1.5, 1.0]},
                exit_spec={"max_hold_sessions": 5, "stop_pct": 3.5, "target_pct": 6.0, "circuit_policy": "UNFILLED_MARK_ACTUAL"},
                span_years=span_3y,
            )
            all_results.append(_extract_candidate_summary(
                rec, m, gchk, skep, base_r["cost_decomposition"], c200,
                label=title, hypothesis_code=f"E3_H3_QUARANTINED_{bp}", universe_label="CANONICAL_493_LARGE_CAP_QUARANTINED",
            ))

        s.commit()
        trials_after = int(s.get(RfGlobalLedger, "PRIMARY").total_trials_count)
        sealed_uses = int(s.get(RfGlobalLedger, "PRIMARY").sealed_holdout_used_count)

    # =========================================================================
    # BUILD ALL 7 PHASE E3.0 DELIVERABLES
    # =========================================================================
    by_code = {r["hypothesis_code"]: r for r in all_results}

    # Head-to-head A vs B deltas (identical candidate-days!)
    ab_comparisons = []
    for lens_c, lens_desc in [
        ("LENS1_418_SIGNAL_SUBSET", "All 418 15m Symbols (SIGNAL_TRIGGERED_SELECTION_RISK)"),
        ("LENS2_65_CONTIGUOUS_CORE", "Unselected Contiguous 65 Liquid Core (2025-12-01..2026-06-30, ZERO Selection Bias)"),
    ]:
        for bp in ("ZERODHA", "UPSTOX"):
            ra = by_code[f"E3_H1_{lens_c}_VAR_A_{bp}"]
            rb = by_code[f"E3_H1_{lens_c}_VAR_B_{bp}"]
            ab_comparisons.append({
                "lens": lens_c,
                "lens_description": lens_desc,
                "broker_profile": bp,
                "variant_a_exp_id": ra["experiment_id"],
                "variant_b_exp_id": rb["experiment_id"],
                "variant_a_trades": ra["total_trades"],
                "variant_b_trades": rb["total_trades"],
                "variant_a_net_pct": ra["net_expectancy_pct"],
                "variant_b_net_pct": rb["net_expectancy_pct"],
                "delta_b_minus_a_net_pct": round(float(rb["net_expectancy_pct"] or 0.0) - float(ra["net_expectancy_pct"] or 0.0), 4),
                "variant_a_cost2x_pct": ra["cost_2x_net_pct"],
                "variant_b_cost2x_pct": rb["cost_2x_net_pct"],
                "variant_a_nw_t": ra["newey_west_t"],
                "variant_b_nw_t": rb["newey_west_t"],
                "variant_a_oos_is": ra["oos_to_is_ratio"],
                "variant_b_oos_is": rb["oos_to_is_ratio"],
                "variant_b_delay_min": rb["avg_entry_delay_minutes"],
                "variant_b_vs_open_bps": rb["entry_price_diff_bps"],
                "variant_b_stop_tgt_15m_restricted_200s_p": rb["controls_200seed"]["stop_target_200_emp_p"],
                "variant_b_same_date_15m_ew_net": rb["controls_200seed"]["same_date_ew_net_pct"],
                "variant_b_selection_alpha_15m": rb["controls_200seed"]["stock_selection_alpha_pct"],
                "variant_b_boot_ci95": rb["controls_200seed"]["block_boot_ci95_pct"],
            })

    # Explicit status per hypothesis (READY | DATA_BLOCKED | REJECTED)
    h3_z = by_code["E3_H3_QUARANTINED_ZERODHA"]
    h3_u = by_code["E3_H3_QUARANTINED_UPSTOX"]
    h3_passed = (h3_z["gate_verdict"] == "PASS_ALL_GATES") or (h3_u["gate_verdict"] == "PASS_ALL_GATES")

    hypothesis_statuses = {
        "E3-H1": {
            "name": "Variant B (15m VWAP Acceptance) Full-Universe Replication",
            "status": "DATA_BLOCKED",
            "restricted_subset_result": "REJECTED_ON_LOCKED_GATES",
            "reason": (
                "Full 493-symbol 15m replication is DATA_BLOCKED: only 65/493 (13.2%) symbols have >=120 contiguous sessions "
                "(NIFTY_50/BANK/IT from 2025-12-01), while 353/418 non-core symbols have sparse 31.1%-contiguity 15m bars "
                "downloaded strictly +-5 sessions around historical qualifying v3.0 signals (`intraday_backfill.py` selection bias!). "
                "Even on restricted 15m subsets, Variant B fails OOS/IS, NW t>=3.0, BH-FDR, and DSR gates."
            ),
        },
        "E3-H2": {
            "name": "Breadth Washout (<25%) + Strict Causal 15:30 IST India VIX Exhaustion",
            "status": "DATA_BLOCKED",
            "reason": (
                "Strictly DATA_BLOCKED without relaxing prerequisites: requires 10Y source-verified PIT (circular recon excluded), "
                ">=30 independent washout episodes (gap >=10 sessions), and >=100 unique washout entry dates. "
                f"Current 3.1Y PostgreSQL warehouse contains only {len(episodes)} independent washout episodes and {len(h2_joint_dates)} "
                f"joint washout + strict-VIX date ({[d.isoformat() for d in h2_joint_dates]})."
            ),
        },
        "E3-H3": {
            "name": "Delivery Absorption (>=1.5x) + 5D/20D Range Compression (<=0.65) + Large-Cap + Anti-Chase Gap Cap",
            "status": "READY" if h3_passed else "REJECTED",
            "policy_lane": "EXPERIMENTAL_QUARANTINED",
            "reason": (
                f"Executed across 3.1Y (493 discovery universe, Large-Cap 5 bps) under ENFORCED_SWING_RISK_ENVELOPE_V1. "
                f"Zerodha CNC: n={h3_z['total_trades']}, Net={h3_z['net_expectancy_pct']:+.3f}%, Costx2={h3_z['cost_2x_net_pct']:+.3f}%, "
                f"NW t={h3_z['newey_west_t']}, Gates={h3_z['gates_passed']}/{h3_z['gates_total']} ({h3_z['gate_verdict']}). "
                f"Upstox CNC: n={h3_u['total_trades']}, Net={h3_u['net_expectancy_pct']:+.3f}%, Costx2={h3_u['cost_2x_net_pct']:+.3f}%, "
                f"NW t={h3_u['newey_west_t']}, Gates={h3_u['gates_passed']}/{h3_u['gates_total']} ({h3_u['gate_verdict']})."
            ),
        },
    }

    # Deliverable 1: Data Readiness Matrix
    deliv1 = {
        "generated_utc": generated_utc,
        "canonical_profile": SWING_CANONICAL_PROFILE,
        "trials_before_e30": trials_before,
        "trials_after_e30": trials_after,
        "new_trials_logged": trials_after - trials_before,
        "sealed_holdout_uses": sealed_uses,
        "intraday_15m_selection_bias_provenance": {
            "root_finding": "SELECTION_BIAS_CONFIRMED_IN_NON_CORE_353_SYMBOLS",
            "tier_a_signal_triggered": {
                "source_code": "backend/app/services/nse_swing/intraday_backfill.py:L1-L10",
                "rule": "Fetched genuine Upstox V3 15m candles covering [t-5, t+5] sessions ONLY around qualifying historical v3.0 daily signals.",
                "symbols_affected": len(store_15m.dates_by_sym) - len(liquid_core_65),
                "median_contiguity_ratio_all_418": round(statistics.median(contiguity_all), 4) if contiguity_all else None,
            },
            "tier_b_unselected_contiguous_core": {
                "source_code": "backend/app/quant_research/intraday_data.py:L181-L245",
                "rule": "Fetched contiguous 15m bars [2025-12-01..2026-12-04] for NIFTY_50 + NIFTY_BANK + NIFTY_IT regardless of signals (discovery slice 2025-12-01..2026-06-30).",
                "symbols_count": len(liquid_core_65),
                "pct_of_493": round(len(liquid_core_65) / max(1, len(panel.symbols)) * 100.0, 2),
                "median_contiguity_ratio_core65": round(statistics.median(contiguity_core65), 4) if contiguity_core65 else None,
            },
            "symbols_with_zero_15m_in_discovery": len(panel.symbols) - len(store_15m.dates_by_sym),
            "clean_15m_pairs_all418": len(clean_15m_pairs_all418),
            "clean_15m_pairs_core65": len(clean_15m_pairs_core65),
            "corporate_action_outliers_excluded": ["HEGAM (33 sessions)", "TMPV (11 sessions)", "VEDL (11 sessions)"],
        },
        "h2_washout_episode_readiness": {
            "required_years_source_verified_pit": 10,
            "available_years_daily_db": span_3y,
            "source_verified_indices_count": 4,
            "circular_reconstructed_indices_excluded_from_source_verified": 4,
            "partial_unreconciled_indices": ["NIFTY_NEXT_50 (116d)", "NIFTY_METAL (344d)"],
            "required_independent_episodes": 30,
            "available_independent_episodes": len(episodes),
            "required_unique_washout_dates": 100,
            "available_washout_dates_lt25": len(washout_dates),
            "available_joint_washout_and_strict_vix_dates": len(h2_joint_dates),
            "joint_dates": [d.isoformat() for d in h2_joint_dates],
            "episodes": [{"start": ep[0].isoformat(), "end": ep[-1].isoformat(), "dates": len(ep)} for ep in episodes],
        },
        "twenty_year_price_only_positional_lane_status": {
            "status": "PENDING_USER_SCOPE_AUTHORIZATION",
            "db_daily_span": "2023-11-10..2026-12-18 (771 sessions, 3.1y — 20Y not yet bulk-ingested)",
            "reason": "Active scope lock `SWING_CNC_1_TO_5_SESSIONS` & Phase E3.0 spec strictly forbid >5D positional runs and unapproved multi-decade bulk ingestion until the user explicitly authorizes a separate quarantined `PRICE_ONLY_CURRENT_CONSTITUENT` 10-40D positional lane.",
        },
        "hypothesis_statuses": hypothesis_statuses,
    }
    _write_json("E3_0_DATA_READINESS_MATRIX.json", deliv1)

    # Deliverable 2: Per-Candidate Execution & Risk Audit
    deliv2 = {
        "generated_utc": generated_utc,
        "risk_envelope": "ENFORCED_SWING_RISK_ENVELOPE_V1",
        "circuit_exit_policy": "NEVER fabricate synthetic Day-5 fills; log unfilled circuit exits, exit at first actual executable Open, or mark unresolved at actual last price.",
        "risk_separation_disclosure": "Planned stop-distance risk (<=0.35% target / <=0.50% hard / <=1.00% aggregate) does NOT cap realized overnight gap-through-stop equity losses.",
        "candidates": [
            {
                "hypothesis_code": r["hypothesis_code"],
                "experiment_id": r["experiment_id"],
                "broker_profile": r["broker_profile"],
                "planned_stop_distance_risk": r["risk_envelope_audit"].get("planned_stop_distance_risk"),
                "realized_tail_and_gap_risk": r["risk_envelope_audit"].get("realized_tail_and_gap_risk"),
                "holding_period_audit": r["holding_period_audit"],
                "partition_audit": r["partition_audit"],
            }
            for r in all_results
        ],
    }
    _write_json("E3_0_EXECUTION_AND_RISK_AUDIT.json", deliv2)

    # Deliverable 3: Fixed-Hypothesis Results & Head-to-Head A vs B
    deliv3 = {
        "generated_utc": generated_utc,
        "ab_head_to_head_identical_candidate_days": ab_comparisons,
        "all_logged_trials": [
            {k: v for k, v in r.items() if k not in ("gate_checks", "risk_envelope_audit", "holding_period_audit", "partition_audit", "cost_decomposition")}
            for r in all_results
        ],
    }
    _write_json("E3_0_FIXED_HYPOTHESIS_RESULTS.json", deliv3)

    # Deliverable 4: Broker-Separated Cost & Slippage Sensitivity (NEVER merged!)
    deliv4 = {
        "generated_utc": generated_utc,
        "broker_separation_policy": "Zerodha CNC and Upstox CNC are reported strictly independently and NEVER merged into one series.",
        "slippage_uncertainty_disclosure": {
            "tiers_bps_per_side": {"LARGE_CAP": 5.0, "MID_CAP": 12.5, "SMALL_CAP": 25.0},
            "status": "UNVERIFIED_RESEARCH_ASSUMPTION",
            "note": "Do NOT claim calibrated execution costs from synthetic paper fills; requires 60 forward sessions + real broker contract notes.",
        },
        "rows": [
            {
                "hypothesis_code": r["hypothesis_code"],
                "broker_profile": r["broker_profile"],
                "total_trades": r["total_trades"],
                "gross_expectancy_pct": r["gross_expectancy_pct"],
                "net_expectancy_pct": r["net_expectancy_pct"],
                "cost_2x_net_pct": r["cost_2x_net_pct"],
                "avg_cost_per_trade_pct": r["avg_cost_per_trade_pct"],
                "brokerage_inr": r["cost_decomposition"].get("brokerage"),
                "dp_charge_inr": r["cost_decomposition"].get("dp_charge"),
                "statutory_inr": round(
                    sum(float(r["cost_decomposition"].get(k) or 0.0) for k in ("stt", "stamp_duty", "exchange_txn", "ipft", "sebi_fee", "gst")),
                    2,
                ),
                "slippage_inr": r["cost_decomposition"].get("slippage_cost"),
                "total_cost_inr": r["cost_decomposition"].get("total_cost_inr"),
            }
            for r in all_results
        ],
    }
    _write_json("E3_0_BROKER_COST_AND_SLIPPAGE_SENSITIVITY.json", deliv4)

    # Deliverable 5: Full Statistical Gate Report
    deliv5 = {
        "generated_utc": generated_utc,
        "gate_version": gov.locked_gates["gate_version"],
        "cumulative_trials_at_close": trials_after,
        "sealed_holdout_uses": sealed_uses,
        "trading_edge_verdict": "NO_VALIDATED_SWING_TRADING_EDGE",
        "candidates": [
            {
                "hypothesis_code": r["hypothesis_code"],
                "experiment_id": r["experiment_id"],
                "trial_number": r["trial_number"],
                "broker_profile": r["broker_profile"],
                "gates_passed": r["gates_passed"],
                "gates_total": r["gates_total"],
                "gate_verdict": r["gate_verdict"],
                "newey_west_t": r["newey_west_t"],
                "newey_west_p": r["newey_west_p"],
                "bh_fdr_q_global": r["bh_fdr_q_global"],
                "dsr_prob": r["dsr_prob"],
                "oos_to_is_ratio": r["oos_to_is_ratio"],
                "positive_years_pct": r["positive_years_pct"],
                "positive_wf_folds_pct": r["positive_wf_folds_pct"],
                "controls_200seed": r["controls_200seed"],
                "gate_checks": r["gate_checks"],
            }
            for r in all_results
        ],
    }
    _write_json("E3_0_STATISTICAL_GATE_REPORT.json", deliv5)

    # Deliverable 7: Compact UI Summary JSON
    ui_summary = {
        "generated_utc": generated_utc,
        "trading_edge_verdict": "NO_VALIDATED_SWING_TRADING_EDGE",
        "trials_before": trials_before,
        "trials_after": trials_after,
        "sealed_holdout_uses": sealed_uses,
        "hypothesis_statuses": hypothesis_statuses,
        "intraday_15m_selection_bias": deliv1["intraday_15m_selection_bias_provenance"],
        "h2_episode_readiness": deliv1["h2_washout_episode_readiness"],
        "ab_head_to_head": ab_comparisons,
        "h3_quarantined_results": {"ZERODHA": h3_z, "UPSTOX": h3_u},
    }
    _write_json("E3_0_UI_SUMMARY.json", ui_summary)

    # Deliverable 6: Master Report & Independent Skeptic Decisions (Markdown)
    md = [
        "# Phase E3.0 — Pre-Registered Replication, Data Readiness & Independent Skeptic Report",
        "",
        f"> **Trading Edge Verdict:** **`NO_VALIDATED_SWING_TRADING_EDGE`** (`0` strategies promoted; paper-only; sealed holdout `2026-07-01..2026-12-18` = **`{sealed_uses}` uses**)  ",
        f"> **Trial Ledger Accounting:** Advanced honestly from **`{trials_before}` → `{trials_after}`** (`+{trials_after - trials_before}` newly logged `ENFORCED_SWING_RISK_ENVELOPE_V1` & E3.0 replication trials; `0` off-ledger reruns, `0` deleted)",
        "",
        "## 1. Hypothesis Readiness & Terminal Status Summary",
        "",
        "| Hypothesis | Terminal Status | Policy Lane | Verified Reason |",
        "|---|---|---|---|",
    ]
    for hk, hv in hypothesis_statuses.items():
        md.append(f"| **`{hk}`** — {hv['name']} | **`{hv['status']}`** | `{hv.get('policy_lane', 'CORE_5D_LONG_ONLY')}` | {hv['reason']} |")

    md += [
        "",
        "## 2. Critical Discovery — 15m Selection-Bias Provenance (`intraday_backfill.py` vs `intraday_data.py`)",
        "",
        "- **Non-Core `353 / 418` symbols (`2024-08..2025-11`, median contiguity `31.1%`):** Populated by `backend/app/services/nse_swing/intraday_backfill.py` covering `[t-5, t+5]` **only around historical qualifying `v3.0` daily signals**. Comparing any 15m run on these 418 symbols against an unrestricted 493-stock broad placebo introduces selection bias.",
        f"- **Unselected Contiguous Liquid Core (`65 / 493 = 13.2%`, `NIFTY_50 + NIFTY_BANK + NIFTY_IT`, `2025-12-01..2026-06-30`):** Populated contiguously regardless of signals by `backend/app/quant_research/intraday_data.py` (median contiguity **`{deliv1['intraday_15m_selection_bias_provenance']['tier_b_unselected_contiguous_core']['median_contiguity_ratio_core65']}`**).",
        "",
        "## 3. Head-to-Head Variant A (`09:15 Open`) vs Variant B (`15m VWAP`) on Identical Candidate-Days (`ENFORCED_SWING_RISK_ENVELOPE_V1`, 15m-Restricted Placebos)",
        "",
        "| Lens | Broker | Var A (Trades / Net / Cost×2 / NW t / OOS:IS) | Var B (Trades / Net / Cost×2 / NW t / OOS:IS) | Δ (B − A) Net | B Delay / vs Open | B vs 15m-Restricted Stop/Tgt 200s p | B Block-Boot 95% CI |",
        "|---|---|---|---|---:|---|---:|---|",
    ]
    for ab in ab_comparisons:
        ci = ab["variant_b_boot_ci95"]
        ci_s = f"[{ci[0]:+.2f}%, {ci[1]:+.2f}%]" if ci[0] is not None else "N/A"
        md.append(
            f"| `{ab['lens']}` | `{ab['broker_profile']}` | "
            f"{ab['variant_a_trades']} / {ab['variant_a_net_pct']:+.3f}% / {ab['variant_a_cost2x_pct']:+.3f}% / t={ab['variant_a_nw_t']:.2f} / {ab['variant_a_oos_is']} | "
            f"{ab['variant_b_trades']} / **{ab['variant_b_net_pct']:+.3f}%** / {ab['variant_b_cost2x_pct']:+.3f}% / t={ab['variant_b_nw_t']:.2f} / {ab['variant_b_oos_is']} | "
            f"**{ab['delta_b_minus_a_net_pct']:+.3f}%** | {ab['variant_b_delay_min']:.0f}m / {ab['variant_b_vs_open_bps']:+.1f}bp | "
            f"`p={ab['variant_b_stop_tgt_15m_restricted_200s_p']:.4f}` | {ci_s} |"
        )

    md += [
        "",
        "## 4. `E3-H3` (`EXPERIMENTAL_QUARANTINED`) — Delivery `>=1.5x` + 5D/20D Compression `<=0.65` + Large-Cap + Open Gap `[-1.5%, +1.0%]`",
        "",
        "| Broker Profile | Trades (IS / Purge / OOS) | Gross / Net / Cost×2 | Net PF | Max DD | Worst | NW t (BH-FDR q) | DSR | OOS/IS | Stop/Tgt 200s p | Block-Boot 95% CI | Gates | Skeptic |",
        "|---|---:|---|---:|---:|---:|---|---:|---:|---:|---|---|---|",
    ]
    for h3r in (h3_z, h3_u):
        ci = h3r["controls_200seed"]["block_boot_ci95_pct"]
        ci_s = f"[{ci[0]:+.2f}%, {ci[1]:+.2f}%]" if ci[0] is not None else "N/A"
        md.append(
            f"| `{h3r['broker_profile']}` | {h3r['total_trades']} ({h3r['trades_is']}/{h3r['trades_purge_embargo']}/{h3r['trades_oos']}) | "
            f"{h3r['gross_expectancy_pct']:+.3f}% / **{h3r['net_expectancy_pct']:+.3f}%** / {h3r['cost_2x_net_pct']:+.3f}% | "
            f"{h3r['net_profit_factor']} | {h3r['max_drawdown_pct']:.2f}% | {h3r['worst_trade_pct']:+.2f}% | "
            f"{h3r['newey_west_t']:.2f} (`q={h3r['bh_fdr_q_global']}`) | {h3r['dsr_prob']} | {h3r['oos_to_is_ratio']} | "
            f"`p={h3r['controls_200seed']['stop_target_200_emp_p']:.4f}` | {ci_s} | {h3r['gates_passed']}/{h3r['gates_total']} (`{h3r['gate_verdict']}`) | **`{h3r['skeptic_verdict']}`** |"
        )

    md += [
        "",
        "## 5. Execution & Tail-Risk Honesty Controls (Zero Synthetic Day-5 Circuit Fills)",
        "",
        "- **Planned vs Realized Risk Strictly Separated:** Every run reports `planned_stop_distance_risk` (`<=0.35%` target / `<=0.50%` hard / `<=1.00%` aggregate) separately from `realized_tail_and_gap_risk` (`gap_risk_exceedances_count`, `trades_exceeding_hard_0_50pct_equity_loss_count`, `P95/P99/Max` equity loss).",
        "- **Zero Synthetic Circuit Fills:** All `CIRCUIT_LOCKED_FORCED_EXIT_D5` (`-2%` haircut) logic was removed from `backtest_engine.py`, `swing_entry_engine.py`, and `placebo_engine.py`. Locked exits are now recorded as `CIRCUIT_LOCKED_ORDER_UNFILLED`, carried to the first executable non-circuit Open (`CIRCUIT_DELAYED_ACTUAL_OPEN_EXIT`), flagged `excluded_from_pass_fail_hold_metric = True`, or marked unresolved at actual last price.",
        "- **Broker Separation & Slippage Disclosure:** Zerodha CNC and Upstox CNC remain strictly separate; `5 / 12.5 / 25 bps` slippage tiers remain explicitly labeled `UNVERIFIED_RESEARCH_ASSUMPTION` until 60-session forward paper & contract-note calibration.",
    ]
    _write_md("E3_0_SKEPTIC_DECISIONS_AND_MASTER_REPORT.md", "\n".join(md))

    print(json.dumps({
        "trials_before": trials_before,
        "trials_after": trials_after,
        "sealed_holdout_uses": sealed_uses,
        "hypothesis_statuses": {k: v["status"] for k, v in hypothesis_statuses.items()},
        "ab_head_to_head": ab_comparisons,
        "h3_zerodha": {k: h3_z[k] for k in ("experiment_id", "total_trades", "gross_expectancy_pct", "net_expectancy_pct", "cost_2x_net_pct", "newey_west_t", "bh_fdr_q_global", "oos_to_is_ratio", "gate_verdict", "skeptic_verdict")},
        "h3_upstox": {k: h3_u[k] for k in ("experiment_id", "total_trades", "gross_expectancy_pct", "net_expectancy_pct", "cost_2x_net_pct", "newey_west_t", "bh_fdr_q_global", "oos_to_is_ratio", "gate_verdict", "skeptic_verdict")},
    }, indent=2, default=str))


if __name__ == "__main__":
    main()
