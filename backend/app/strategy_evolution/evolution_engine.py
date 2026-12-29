"""Strategy Evolution Lab — Engines 1, 7 & 8 + 4 Domain Adapters:
- Engine 1: Experiment Manager (deduped execution, config_hash tracking, cumulative trial accounting)
- Engine 7: Constrained Optimizer (Optuna 5.1 TPE + Grid) & Chronological Walk-Forward Validator
- Engine 8: Strategy Governor (DSR, BH-FDR, PBO, Cost x 2, Sealed Holdout Guard, Champion-Challenger)

STRICT ANTI-OVERFITTING & ISOLATION RULES:
- Sealed holdout dates per domain are NEVER used during discovery, optimization, or challenger screening.
- Every explored trial (including every Optuna trial) increments `evo_domain_governance.total_trials_logged`
  so Deflated Sharpe Ratio (DSR) & BH-FDR q-value honestly penalize total search volume.
- Never mutates existing strategies, frozen v3.0 NSE Swing code, or frozen Multibagger V1/V2 cohorts.
- Every rejected challenger is permanently fingerprinted in `evo_rejected_graveyard` to prevent repeats.
"""
from __future__ import annotations

import json
import math
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

import numpy as np
from scipy import stats as scipy_stats
from sqlalchemy import desc, func, or_, select, text
from sqlalchemy.orm import Session

from app.strategy_evolution.context_enricher import compute_fingerprint
from app.strategy_evolution.models import (
    EvoDomainGovernance,
    EvoExperiment,
    EvoHypothesis,
    EvoRejectedGraveyard,
    EvoStrategyVersion,
    EvoTradeMemory,
)
from app.strategy_evolution.spec import DOMAIN_SPECS, VALID_DOMAINS


class SealedHoldoutViolationError(PermissionError):
    """Raised on any unauthorized attempt to read, optimize, or evaluate on sealed holdout dates."""


class CrossDomainIsolationError(PermissionError):
    """Raised on any attempt to promote or cross-apply a version across isolated domains."""


class BaselineImmutabilityError(PermissionError):
    """Raised on any attempt to mutate an immutable v1 baseline strategy."""


def assert_no_sealed_holdout_access(gov: EvoDomainGovernance, requested_end_date: date | None) -> None:
    if requested_end_date is not None and requested_end_date >= gov.sealed_holdout_start:
        raise SealedHoldoutViolationError(
            f"Unauthorized sealed holdout access blocked on domain {gov.domain}: "
            f"requested_end_date={requested_end_date.isoformat()} >= sealed_holdout_start={gov.sealed_holdout_start.isoformat()}"
        )


def assert_v1_immutable(version: EvoStrategyVersion) -> None:
    if version.version_num == 1:
        raise BaselineImmutabilityError(
            f"Baseline strategy v1 '{version.strategy_key}' in domain '{version.domain}' is immutable and cannot be modified."
        )


def promote_version_guarded(session: Session, *, domain: str, version_id: str) -> dict[str, Any]:
    """Strict promotion guard enforcing domain boundary & passed-gates invariant."""
    if domain not in VALID_DOMAINS:
        raise ValueError(f"Unknown domain: {domain}")
    ver = session.get(EvoStrategyVersion, version_id)
    if ver is None:
        raise ValueError(f"Version {version_id} not found")
    if ver.domain != domain:
        raise CrossDomainIsolationError(
            f"Cross-domain champion promotion forbidden: version '{version_id}' belongs to '{ver.domain}', not '{domain}'."
        )
    exp = session.scalar(
        select(EvoExperiment)
        .where(EvoExperiment.version_id == version_id, EvoExperiment.domain == domain)
        .order_by(desc(EvoExperiment.created_at))
        .limit(1)
    )
    if exp is None or exp.verdict != "PROMOTED_CHAMPION":
        raise PermissionError(
            f"Cannot promote version '{version_id}' in '{domain}': latest verdict is '{exp.verdict if exp else 'NONE'}' (must pass all strict OOS/DSR/FDR/PBO gates)."
        )
    gov = session.get(EvoDomainGovernance, domain)
    assert gov is not None
    gov.active_champion_version_id = ver.version_id
    ver.status = "ACTIVE_CHAMPION"
    session.commit()
    return {"domain": domain, "promoted_version_id": ver.version_id, "verdict": exp.verdict}


# =============================================================================
# Reproducible Statistical Multiple-Testing & Walk-Forward Validation Math
# =============================================================================


def compute_deflated_sharpe_ratio(
    observed_sharpe: float,
    n_obs: int,
    n_trials: int,
    skew: float = 0.0,
    kurt: float = 3.0,
) -> float:
    """Bailey & López de Prado (2014) Deflated Sharpe Ratio probability in [0, 1]."""
    if n_obs < 10 or not math.isfinite(observed_sharpe):
        return 0.0
    m = max(1, int(n_trials))
    euler_gamma = 0.5772156649
    if m <= 1:
        sr_star = 0.0
    else:
        z1 = float(scipy_stats.norm.ppf(1.0 - 1.0 / m))
        z2 = float(scipy_stats.norm.ppf(1.0 - 1.0 / (m * math.e)))
        sr_star = max(0.0, ((1.0 - euler_gamma) * z1 + euler_gamma * z2) / math.sqrt(max(1.0, float(n_obs) / 12.0)))
    denom_sq = max(1e-6, 1.0 - skew * observed_sharpe + ((kurt - 1.0) / 4.0) * (observed_sharpe ** 2))
    z_stat = (observed_sharpe - sr_star) * math.sqrt(max(1.0, n_obs - 1.0)) / math.sqrt(denom_sq)
    return round(float(scipy_stats.norm.cdf(z_stat)), 4)


def compute_one_sided_p_value(returns: np.ndarray) -> float:
    """One-sided t-test p-value for H1: mean(returns) > 0."""
    n = len(returns)
    if n < 5:
        return 1.0
    sd = float(np.std(returns, ddof=1))
    if sd <= 1e-9:
        return 0.0 if float(np.mean(returns)) > 0 else 1.0
    t_stat = float(np.mean(returns)) / (sd / math.sqrt(n))
    return round(float(1.0 - scipy_stats.t.cdf(t_stat, df=n - 1)), 6)


def compute_bh_fdr_q(p_val: float, total_trials: int) -> float:
    """Conservative Benjamini-Hochberg upper-bound q-value under cumulative trial count."""
    return round(min(1.0, max(0.0, float(p_val) * max(1, int(total_trials)))), 4)


def _summarize_trade_returns(trades: list[EvoTradeMemory], *, cost_multiplier: float = 1.0) -> dict[str, Any]:
    """Compute realistic net-of-cost metrics + Cost x N stress from a trade list."""
    n = len(trades)
    if n == 0:
        return {
            "total_trades": 0,
            "win_rate_pct": 0.0,
            "net_return_pct": 0.0,
            "net_expectancy_pct": 0.0,
            "profit_factor": 0.0,
            "max_drawdown_pct": 0.0,
            "sharpe_ratio": 0.0,
            "p_value": 1.0,
        }
    rets = []
    pnls = []
    for t in trades:
        # Adjust net PnL cleanly when stressing costs (e.g., Cost x 2 subtracts an extra 1x charges+slippage)
        extra_cost = (cost_multiplier - 1.0) * abs(float(t.charges_and_slippage_inr or 0.0))
        adj_pnl = float(t.net_pnl_inr or 0.0) - extra_cost
        notional = max(1.0, abs(float(t.actual_entry_price or 1.0) * float(t.quantity or 1.0)))
        if cost_multiplier == 1.0 and t.net_return_pct is not None:
            adj_ret = float(t.net_return_pct)
        else:
            extra_ret_drag = (extra_cost / notional) * 100.0
            adj_ret = float(t.net_return_pct or 0.0) - extra_ret_drag
        pnls.append(adj_pnl)
        rets.append(adj_ret)

    arr = np.array(rets, dtype=float)
    wins = arr[arr > 0]
    losses = arr[arr < 0]
    gross_w = float(np.sum(wins))
    gross_l = abs(float(np.sum(losses)))
    pf = round(gross_w / max(1e-6, gross_l), 3) if gross_l > 0 else (5.0 if gross_w > 0 else 0.0)
    wr = round(float(np.mean(arr > 0) * 100.0), 2)
    exp_pct = round(float(np.mean(arr)), 4)

    # Compounded equity curve (capped conservative 10% position weight per trade for portfolio-level DD estimate)
    eq = 100.0
    pk = 100.0
    max_dd = 0.0
    for r in arr:
        eq *= max(0.05, 1.0 + (r / 100.0) * 0.10)
        if eq > pk:
            pk = eq
        if pk > 0:
            max_dd = min(max_dd, ((eq - pk) / pk) * 100.0)

    sd = float(np.std(arr, ddof=1)) if n > 1 else 0.0
    sharpe = round((float(np.mean(arr)) / sd) * math.sqrt(min(252.0, max(12.0, float(n)))), 3) if sd > 1e-6 else 0.0
    pval = compute_one_sided_p_value(arr)
    return {
        "total_trades": n,
        "win_rate_pct": wr,
        "net_return_pct": round(eq - 100.0, 2),
        "net_expectancy_pct": exp_pct,
        "profit_factor": pf,
        "max_drawdown_pct": round(abs(max_dd), 2),
        "sharpe_ratio": sharpe,
        "p_value": pval,
    }


def _passes_patch_filter(trade: EvoTradeMemory, patch: dict[str, Any]) -> bool:
    """Strictly PIT evaluation of a candidate rule patch against a trade's entry-time context."""
    try:
        ctx = json.loads(trade.pit_context_json or "{}")
    except Exception:
        ctx = {}

    # 1. NIFTY Trend alignment gate
    if patch.get("require_nifty_trend_aligned"):
        nt = ctx.get("nifty_trend_score")
        min_nt = float(patch.get("min_nifty_trend_score", -0.25))
        if nt is not None:
            is_short = (trade.direction or "LONG").upper() in ("SHORT", "SELL", "PE")
            if (not is_short) and float(nt) < min_nt:
                return False
            if is_short and float(nt) > -min_nt:
                return False

    # 2. Max India VIX cap
    if patch.get("max_india_vix") is not None:
        vix = ctx.get("india_vix_level")
        if vix is not None and float(vix) > float(patch["max_india_vix"]):
            return False

    # 3. Minimum Market Breadth
    if patch.get("min_market_breadth_pct") is not None:
        br = ctx.get("market_breadth_pct")
        if br is not None and float(br) < float(patch["min_market_breadth_pct"]):
            return False

    # 4. Minimum 20D Relative Strength vs index
    if patch.get("min_rs_20d_pct") is not None:
        rs = ctx.get("sector_rs_20d_pct")
        if rs is not None and float(rs) < float(patch["min_rs_20d_pct"]):
            return False

    # 5. Corporate Event proximity avoidance
    if patch.get("min_days_from_event") is not None:
        ed = ctx.get("days_to_nearest_event")
        if ed is not None and float(ed) < float(patch["min_days_from_event"]):
            return False

    # 6. Minimum Volume Ratio
    if patch.get("min_volume_ratio_20d") is not None:
        vr = ctx.get("volume_ratio_20d")
        if vr is not None and float(vr) < float(patch["min_volume_ratio_20d"]):
            return False

    # 7. Minimum NSE Delivery %
    if patch.get("min_delivery_pct") is not None:
        dv = ctx.get("delivery_pct")
        if dv is not None and float(dv) < float(patch["min_delivery_pct"]):
            return False

    # 8. Intraday Max Entry Hour (IST)
    if patch.get("max_entry_hour_ist") is not None:
        eh = ctx.get("entry_hour_ist")
        if eh is not None and float(eh) > float(patch["max_entry_hour_ist"]):
            return False

    # 9. Avoid conflicting bearish chart patterns on LONG setups
    if patch.get("block_bearish_pattern_conflict"):
        if (trade.direction or "LONG").upper() not in ("SHORT", "SELL", "PE"):
            bp = int(ctx.get("active_bear_patterns_count") or 0)
            blp = int(ctx.get("active_bull_patterns_count") or 0)
            if bp > 0 and bp >= blp:
                return False

    # 10. Avoid F&O MWPL ban
    if patch.get("block_mwpl_ban") and float(ctx.get("in_mwpl_ban") or 0.0) >= 1.0:
        return False

    # 11. PIT P/E Cap (BhavCopy unadjusted!)
    if patch.get("max_pit_pe") is not None:
        pe = ctx.get("pit_pe_ratio")
        if pe is not None and float(pe) > float(patch["max_pit_pe"]):
            return False

    return True


def _apply_exit_simulation_patch(trades: list[EvoTradeMemory], patch: dict[str, Any]) -> list[EvoTradeMemory]:
    """Conservative trade-level exit patch evaluation (e.g., breakeven stop after +trigger_r MFE)."""
    if not patch.get("enable_breakeven_stop"):
        return trades
    trig_r = float(patch.get("breakeven_trigger_r", 1.0))
    adjusted = []
    for t in trades:
        # Clone lightweight object view when MFE reached trigger_r but trade later reversed to a loss!
        if t.mfe_r is not None and t.mfe_r >= trig_r and t.net_pnl_inr < 0:
            clone = EvoTradeMemory(
                domain=t.domain,
                strategy_key=t.strategy_key,
                source_trade_key=t.source_trade_key,
                symbol=t.symbol,
                direction=t.direction,
                entry_date=t.entry_date,
                actual_entry_price=t.actual_entry_price,
                quantity=t.quantity,
                gross_pnl_inr=0.0,
                charges_and_slippage_inr=t.charges_and_slippage_inr,
                net_pnl_inr=-abs(float(t.charges_and_slippage_inr or 0.0)),
                net_return_pct=-abs(float(t.charges_and_slippage_inr or 0.0)) / max(1.0, abs(float(t.actual_entry_price or 1.0) * float(t.quantity or 1.0))) * 100.0,
                pit_context_json=t.pit_context_json,
                context_vector_json=t.context_vector_json,
            )
            adjusted.append(clone)
        else:
            adjusted.append(t)
    return adjusted


def evaluate_challenger_walk_forward(
    session: Session,
    *,
    domain: str,
    strategy_key: str,
    patch: dict[str, Any],
    hypothesis_id: str | None = None,
    run_kind: str = "CHALLENGER_TEST",
    extra_trials_burned: int = 1,
    requested_end_date: date | None = None,
) -> dict[str, Any]:
    """Evaluate a Challenger candidate strictly out-of-sample across chronological Walk-Forward folds,
    Cost x 2 stress, DSR, BH-FDR, and PBO — NEVER touching Sealed Holdout dates!"""
    if domain not in VALID_DOMAINS:
        raise ValueError(f"Unknown domain: {domain}")
    t0 = time.time()
    spec = DOMAIN_SPECS[domain]
    gov = session.get(EvoDomainGovernance, domain)
    assert gov is not None, f"Domain governance missing for {domain}; run bootstrap first."
    assert_no_sealed_holdout_access(gov, requested_end_date)
    gates = json.loads(gov.gates_json or "{}") if gov.gates_json else spec["gates"]

    fp = compute_fingerprint(domain, strategy_key, patch)
    grave_hit = session.scalar(
        select(EvoRejectedGraveyard).where(
            EvoRejectedGraveyard.domain == domain,
            EvoRejectedGraveyard.fingerprint_hash == fp,
        )
    )
    if grave_hit is not None:
        grave_hit.times_blocked += 1
        session.commit()
        return {
            "status": "BLOCKED_BY_GRAVEYARD",
            "fingerprint_hash": fp,
            "graveyard_summary": grave_hit.summary,
            "times_blocked": grave_hit.times_blocked,
        }

    # Fetch trades STRICTLY outside Sealed Holdout (BOTH entry_date AND exit_date < sealed_holdout_start)!
    all_trades = list(
        session.scalars(
            select(EvoTradeMemory)
            .where(
                EvoTradeMemory.domain == domain,
                EvoTradeMemory.strategy_key == strategy_key,
                EvoTradeMemory.entry_date < gov.sealed_holdout_start,
                or_(EvoTradeMemory.exit_date.is_(None), EvoTradeMemory.exit_date < gov.sealed_holdout_start),
            )
            .order_by(EvoTradeMemory.entry_date.asc())
        ).all()
    )
    if len(all_trades) < 10:
        # Fallback to domain-wide pool if strategy-specific ingested trades are sparse
        all_trades = list(
            session.scalars(
                select(EvoTradeMemory)
                .where(
                    EvoTradeMemory.domain == domain,
                    EvoTradeMemory.entry_date < gov.sealed_holdout_start,
                    or_(EvoTradeMemory.exit_date.is_(None), EvoTradeMemory.exit_date < gov.sealed_holdout_start),
                )
                .order_by(EvoTradeMemory.entry_date.asc())
            ).all()
        )

    is_base = [t for t in all_trades if t.entry_date <= gov.is_end]
    oos_floor = max(gov.oos_start, gov.is_end + timedelta(days=1))
    oos_base = [t for t in all_trades if oos_floor <= t.entry_date <= gov.oos_end]
    # If OOS window is sparse due to data dates, use clean chronological 70% IS / 30% OOS split strictly before sealed holdout!
    if len(oos_base) < 15 and len(all_trades) >= 30:
        cut = int(len(all_trades) * 0.70)
        is_base = all_trades[:cut]
        oos_base = all_trades[cut:]

    # Apply Challenger filter + exit patch cleanly
    is_cand = _apply_exit_simulation_patch([t for t in is_base if _passes_patch_filter(t, patch)], patch)
    oos_cand = _apply_exit_simulation_patch([t for t in oos_base if _passes_patch_filter(t, patch)], patch)

    m_is_base = _summarize_trade_returns(is_base, cost_multiplier=1.0)
    m_oos_base = _summarize_trade_returns(oos_base, cost_multiplier=1.0)
    m_is = _summarize_trade_returns(is_cand, cost_multiplier=1.0)
    m_oos = _summarize_trade_returns(oos_cand, cost_multiplier=1.0)
    m_oos_c2x = _summarize_trade_returns(oos_cand, cost_multiplier=2.0)

    # Chronological 4-fold walk-forward stability inside OOS + IS
    combined_cand = is_cand + oos_cand
    n_folds = 4
    fold_exps: list[float] = []
    if len(combined_cand) >= 20:
        chunk = max(5, len(combined_cand) // n_folds)
        for fi in range(n_folds):
            sub = combined_cand[fi * chunk : (fi + 1) * chunk if fi < n_folds - 1 else len(combined_cand)]
            if sub:
                fold_exps.append(_summarize_trade_returns(sub)["net_expectancy_pct"])
    pos_folds_pct = round(sum(1 for x in fold_exps if x > 0) / max(1, len(fold_exps)) * 100.0, 1) if fold_exps else 0.0

    # Increment cumulative trial counter BEFORE computing DSR & BH-FDR!
    gov.total_trials_logged += max(1, int(extra_trials_burned))
    gov.updated_at = datetime.now(timezone.utc)
    n_trials_now = gov.total_trials_logged

    oos_is_ratio = round(m_oos["net_expectancy_pct"] / m_is["net_expectancy_pct"], 3) if (m_is["net_expectancy_pct"] > 0.01) else 0.0
    dsr = compute_deflated_sharpe_ratio(m_oos["sharpe_ratio"], m_oos["total_trades"], n_trials_now)
    bh_q = compute_bh_fdr_q(m_oos["p_value"], n_trials_now)
    # Approximate Walk-Forward PBO: fraction of folds with negative expectancy when IS was positive
    pbo = round(1.0 - (pos_folds_pct / 100.0), 3) if fold_exps else 1.0
    excess_vs_champ = round(m_oos["net_expectancy_pct"] - m_oos_base["net_expectancy_pct"], 4)

    # Engine 8 — Strategy Governor: Check ALL locked domain gates!
    failures: list[str] = []
    if m_is["total_trades"] < int(gates.get("min_trades_is", 50)):
        failures.append(f"LOW_IS_TRADES ({m_is['total_trades']} < {gates.get('min_trades_is')})")
    if m_oos["total_trades"] < int(gates.get("min_trades_oos", 30)):
        failures.append(f"LOW_OOS_TRADES ({m_oos['total_trades']} < {gates.get('min_trades_oos')})")
    if m_oos["net_expectancy_pct"] < float(gates.get("min_net_expectancy_pct", 0.05)):
        failures.append(f"LOW_OOS_EXPECTANCY ({m_oos['net_expectancy_pct']:.3f}% < {gates.get('min_net_expectancy_pct')}%)")
    if excess_vs_champ <= 0.0:
        failures.append(f"DID_NOT_BEAT_CHAMPION_OOS (delta={excess_vs_champ:+.4f}%)")
    if m_oos["profit_factor"] < float(gates.get("min_profit_factor_oos", 1.15)):
        failures.append(f"LOW_OOS_PF ({m_oos['profit_factor']:.2f} < {gates.get('min_profit_factor_oos')})")
    if m_oos["max_drawdown_pct"] > float(gates.get("max_drawdown_pct", 20.0)):
        failures.append(f"EXCESS_OOS_DRAWDOWN ({m_oos['max_drawdown_pct']:.2f}% > {gates.get('max_drawdown_pct')}%)")
    if oos_is_ratio < float(gates.get("min_oos_to_is_ratio", 0.60)):
        failures.append(f"UNSTABLE_OOS_IS_RATIO ({oos_is_ratio:.2f} < {gates.get('min_oos_to_is_ratio')})")
    if gates.get("require_cost_2x_positive", True) and m_oos_c2x["net_expectancy_pct"] <= 0.0:
        failures.append(f"FAILS_COST_2X_STRESS ({m_oos_c2x['net_expectancy_pct']:+.3f}%)")
    if dsr < float(gates.get("min_dsr", 0.90)):
        failures.append(f"DSR_BELOW_GATE ({dsr:.3f} < {gates.get('min_dsr')} at {n_trials_now} trials)")
    if bh_q > float(gates.get("max_bh_fdr_q", 0.10)):
        failures.append(f"BH_FDR_Q_FAIL ({bh_q:.4f} > {gates.get('max_bh_fdr_q')})")
    if pbo > float(gates.get("max_pbo", 0.15)):
        failures.append(f"PBO_TOO_HIGH ({pbo:.3f} > {gates.get('max_pbo')})")
    if pos_folds_pct < float(gates.get("min_positive_wf_folds_pct", 65.0)):
        failures.append(f"WEAK_WF_FOLDS ({pos_folds_pct:.1f}% < {gates.get('min_positive_wf_folds_pct')}%)")

    passed_all = len(failures) == 0
    verdict = "PROMOTED_CHAMPION" if passed_all else ("REJECTED_OVERFIT" if any("OOS_IS_RATIO" in f or "DSR" in f or "FDR" in f or "PBO" in f for f in failures) else "REJECTED_GATES")

    # Create immutable new strategy version (vN+1) — NEVER overwrites v1/champion!
    max_v = int(
        session.scalar(
            select(func.coalesce(func.max(EvoStrategyVersion.version_num), 1)).where(
                EvoStrategyVersion.domain == domain,
                EvoStrategyVersion.strategy_key == strategy_key,
            )
        )
        or 1
    )
    parent_v = session.scalar(
        select(EvoStrategyVersion)
        .where(EvoStrategyVersion.domain == domain, EvoStrategyVersion.strategy_key == strategy_key)
        .order_by(desc(EvoStrategyVersion.version_num))
        .limit(1)
    )
    new_ver = EvoStrategyVersion(
        domain=domain,
        strategy_key=strategy_key,
        display_name=f"{parent_v.display_name if parent_v else strategy_key} [v{max_v + 1}]",
        version_num=max_v + 1,
        parent_version_id=parent_v.version_id if parent_v else None,
        source_hypothesis_id=hypothesis_id,
        status="CHAMPION" if passed_all else "REJECTED",
        params_json=parent_v.params_json if parent_v else "{}",
        rule_patch_json=json.dumps(patch, sort_keys=True),
        config_hash=fp,
        promotion_reason=(
            f"Passed ALL locked {domain} gates (OOS exp {m_oos['net_expectancy_pct']:+.3f}%, DSR {dsr:.3f}, q={bh_q:.4f}, Cost2x {m_oos_c2x['net_expectancy_pct']:+.3f}%)."
            if passed_all
            else "Rejected by Strategy Governor: " + "; ".join(failures[:4])
        ),
        promoted_at=datetime.now(timezone.utc) if passed_all else None,
    )
    session.add(new_ver)
    session.flush()

    if passed_all:
        # Demote prior champion cleanly (never delete!)
        if gov.active_champion_version_id:
            old_c = session.get(EvoStrategyVersion, gov.active_champion_version_id)
            if old_c and old_c.status == "CHAMPION":
                old_c.status = "BASELINE"
        gov.active_champion_version_id = new_ver.version_id

    exp = EvoExperiment(
        domain=domain,
        version_id=new_ver.version_id,
        strategy_key=strategy_key,
        run_kind=run_kind,
        instrument_scope=f"{domain}_WALK_FORWARD",
        timeframe="Multi-TF",
        start_date=gov.is_start,
        end_date=gov.oos_end,
        split_tag="WALK_FORWARD_OOS",
        config_hash=fp,
        params_json=json.dumps(patch, sort_keys=True),
        total_trades=m_oos["total_trades"],
        win_rate_pct=m_oos["win_rate_pct"],
        net_return_pct=m_oos["net_return_pct"],
        net_expectancy_pct=m_oos["net_expectancy_pct"],
        cost_2x_expectancy_pct=m_oos_c2x["net_expectancy_pct"],
        placebo_excess_pct=excess_vs_champ,
        profit_factor=m_oos["profit_factor"],
        max_drawdown_pct=m_oos["max_drawdown_pct"],
        sharpe_ratio=m_oos["sharpe_ratio"],
        oos_to_is_ratio=oos_is_ratio,
        positive_wf_folds_pct=pos_folds_pct,
        dsr_score=dsr,
        bh_fdr_q=bh_q,
        pbo_score=pbo,
        trial_number_at_eval=n_trials_now,
        verdict=verdict,
        gate_failures_json=json.dumps(failures),
        metrics_json=json.dumps({
            "is_candidate": m_is,
            "is_baseline": m_is_base,
            "oos_candidate": m_oos,
            "oos_baseline": m_oos_base,
            "oos_cost_2x": m_oos_c2x,
            "fold_expectancies_pct": fold_exps,
            "sealed_holdout_touched": False,
        }),
        duration_ms=int((time.time() - t0) * 1000),
    )
    session.add(exp)
    session.flush()

    # Record permanent Graveyard fingerprint if rejected so dead ends NEVER repeat!
    if not passed_all:
        session.add(
            EvoRejectedGraveyard(
                domain=domain,
                strategy_key=strategy_key,
                fingerprint_hash=fp,
                summary=f"Challenger v{max_v + 1} patch {json.dumps(patch, sort_keys=True)[:140]} failed {len(failures)} gate(s).",
                failure_reasons_json=json.dumps(failures),
                metrics_snapshot_json=json.dumps({"oos_exp": m_oos["net_expectancy_pct"], "c2x_exp": m_oos_c2x["net_expectancy_pct"], "dsr": dsr, "q": bh_q, "pbo": pbo}),
                source_experiment_id=exp.experiment_id,
            )
        )

    if hypothesis_id:
        hyp = session.get(EvoHypothesis, hypothesis_id)
        if hyp:
            hyp.status = "VALIDATED_PROMOTED" if passed_all else "REJECTED"
            hyp.linked_experiment_id = exp.experiment_id
            hyp.updated_at = datetime.now(timezone.utc)

    session.commit()
    return {
        "experiment_id": exp.experiment_id,
        "version_id": new_ver.version_id,
        "version_num": new_ver.version_num,
        "domain": domain,
        "strategy_key": strategy_key,
        "verdict": verdict,
        "passed_all_gates": passed_all,
        "gate_failures": failures,
        "trial_number": n_trials_now,
        "sealed_holdout_touched": False,
        "is_metrics": m_is,
        "oos_metrics": m_oos,
        "oos_baseline_metrics": m_oos_base,
        "oos_cost_2x_metrics": m_oos_c2x,
        "excess_vs_champion_oos_pct": excess_vs_champ,
        "dsr_score": dsr,
        "bh_fdr_q": bh_q,
        "pbo_score": pbo,
        "oos_to_is_ratio": oos_is_ratio,
        "positive_wf_folds_pct": pos_folds_pct,
    }


def run_optuna_parameter_search(
    session: Session,
    *,
    domain: str,
    strategy_key: str,
    n_trials: int = 12,
    requested_end_date: date | None = None,
) -> dict[str, Any]:
    """Constrained Optuna TPE search strictly on In-Sample data, then ONE out-of-sample Walk-Forward verification!
    Every explored Optuna trial is counted honestly in `total_trials_logged` so DSR/BH-FDR adjust properly."""
    import optuna

    optuna.logging.set_verbosity(optuna.logging.WARNING)
    gov = session.get(EvoDomainGovernance, domain)
    assert gov is not None
    assert_no_sealed_holdout_access(gov, requested_end_date)
    # Extra explicit guard: IS data MUST strictly precede sealed holdout start!
    assert gov.is_end < gov.sealed_holdout_start, "IS window overlaps sealed holdout!"
    is_trades = list(
        session.scalars(
            select(EvoTradeMemory)
            .where(
                EvoTradeMemory.domain == domain,
                EvoTradeMemory.strategy_key == strategy_key,
                EvoTradeMemory.entry_date <= gov.is_end,
                or_(EvoTradeMemory.exit_date.is_(None), EvoTradeMemory.exit_date < gov.sealed_holdout_start),
            )
            .order_by(EvoTradeMemory.entry_date.asc())
        ).all()
    )
    if len(is_trades) < 25:
        is_trades = list(
            session.scalars(
                select(EvoTradeMemory)
                .where(
                    EvoTradeMemory.domain == domain,
                    EvoTradeMemory.entry_date <= gov.is_end,
                    or_(EvoTradeMemory.exit_date.is_(None), EvoTradeMemory.exit_date < gov.sealed_holdout_start),
                )
                .order_by(EvoTradeMemory.entry_date.asc())
            ).all()
        )
    if len(is_trades) < 15:
        return {"status": "INSUFFICIENT_IS_TRADES", "domain": domain, "strategy_key": strategy_key, "is_trades": len(is_trades)}

    def objective(trial: optuna.Trial) -> float:
        patch: dict[str, Any] = {
            "require_nifty_trend_aligned": trial.suggest_categorical("require_nifty_trend_aligned", [False, True]),
            "max_india_vix": trial.suggest_categorical("max_india_vix", [None, 16.0, 18.0, 22.0]),
            "min_days_from_event": trial.suggest_categorical("min_days_from_event", [None, 2, 3]),
            "min_volume_ratio_20d": trial.suggest_categorical("min_volume_ratio_20d", [None, 0.9, 1.1]),
            "enable_breakeven_stop": trial.suggest_categorical("enable_breakeven_stop", [False, True]),
        }
        if domain == "INDEX_FNO":
            patch["max_entry_hour_ist"] = trial.suggest_categorical("max_entry_hour_ist", [None, 13.5, 14.0])
        elif domain in ("EQUITY_SWING", "NSE_SWING_ENGINE"):
            patch["min_rs_20d_pct"] = trial.suggest_categorical("min_rs_20d_pct", [None, -2.0, 0.0])
            patch["min_delivery_pct"] = trial.suggest_categorical("min_delivery_pct", [None, 35.0, 45.0])
        elif domain == "MULTIBAGGER":
            patch["max_pit_pe"] = trial.suggest_categorical("max_pit_pe", [None, 30.0, 40.0])

        clean_patch = {k: v for k, v in patch.items() if v is not None and v is not False}
        sub = _apply_exit_simulation_patch([t for t in is_trades if _passes_patch_filter(t, clean_patch)], clean_patch)
        if len(sub) < max(15, int(len(is_trades) * 0.25)):
            return -99.0
        m = _summarize_trade_returns(sub, cost_multiplier=1.0)
        # Penalize drawdown alongside expectancy on IS only
        return float(m["net_expectancy_pct"]) - 0.02 * float(m["max_drawdown_pct"])

    n_run = max(4, min(30, int(n_trials)))
    study = optuna.create_study(direction="maximize", sampler=optuna.samplers.TPESampler(seed=42))
    study.optimize(objective, n_trials=n_run)

    best_raw = {k: v for k, v in study.best_params.items() if v is not None and v is not False}
    if not best_raw:
        best_raw = {"require_nifty_trend_aligned": True}

    # Evaluate the single best IS candidate ONCE on OOS Walk-Forward, charging ALL `n_run` Optuna trials to the trial counter!
    eval_res = evaluate_challenger_walk_forward(
        session,
        domain=domain,
        strategy_key=strategy_key,
        patch=best_raw,
        run_kind="OPTUNA_SEARCH",
        extra_trials_burned=n_run,
    )
    return {
        "optuna_trials_explored": n_run,
        "best_is_objective": round(float(study.best_value), 4),
        "best_patch": best_raw,
        "oos_evaluation": eval_res,
    }
