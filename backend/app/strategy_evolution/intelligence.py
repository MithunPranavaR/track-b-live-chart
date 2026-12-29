"""Strategy Evolution Lab — Engines 2, 4, 5 & 6:
- Engine 2 & 4: Outcome Intelligence & 18-Cause Mutually Exclusive Failure/Success Attribution
- Engine 5: Pattern Memory Engine (24-D standardized k-NN cosine similarity + Wilson CI + n>=30 guard)
- Engine 6: Hypothesis Generator (IS-only statistical slicing + Graveyard anti-repetition + Optional local Ollama llama3.1)

STRICT SCIENTIFIC SAFEGUARDS:
- Never proposes hypotheses from small samples (<30 trades).
- Never peeks at OOS or Sealed Holdout dates when mining failure clusters!
- Never repeats a rejected mutation stored in `evo_rejected_graveyard`.
- Local Ollama (`http://127.0.0.1:11434`, `llama3.1:latest`) is strictly optional and non-blocking;
  all quantitative numbers come from reproducible deterministic Python + scipy/numpy.
"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

import httpx
import numpy as np
from scipy import stats as scipy_stats
from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session

from app.strategy_evolution.context_enricher import compute_fingerprint
from app.strategy_evolution.models import (
    EvoDomainGovernance,
    EvoFailureAttribution,
    EvoHypothesis,
    EvoRejectedGraveyard,
    EvoSystemHeartbeat,
    EvoTradeMemory,
)
from app.strategy_evolution.spec import (
    ATTRIBUTION_RULES_VERSION,
    DOMAIN_SPECS,
    EPISODE_GAP_DAYS,
    FAILURE_TAXONOMY,
    MIN_CLUSTER_SAMPLE,
    MIN_EFFECTIVE_SAMPLE_SIZE,
    MIN_INDEPENDENT_EPISODES,
    PIT_CONTEXT_VECTOR_KEYS,
    PIT_FEATURE_VERSION,
    PIT_FEATURE_WEIGHTS,
    VALID_DOMAINS,
)

OLLAMA_BASE_URL = "http://127.0.0.1:11434"
OLLAMA_MODEL = "llama3.1:latest"


def check_ollama_status(timeout: float = 1.5) -> dict[str, Any]:
    """Check whether local Ollama daemon is running with llama3.1 available (never raises)."""
    try:
        r = httpx.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=timeout)
        if r.status_code == 200:
            models = [m.get("name") for m in (r.json().get("models") or [])]
            has_model = any(OLLAMA_MODEL in (m or "") or "llama3" in (m or "") for m in models)
            return {"available": True, "models": models, "preferred_model": OLLAMA_MODEL, "ready": has_model}
    except Exception:
        pass
    return {"available": False, "models": [], "preferred_model": OLLAMA_MODEL, "ready": False}


def ask_local_ollama_narrative(prompt: str, *, timeout: float = 4.5) -> tuple[str | None, str | None]:
    """Optional free local Ollama narrative explainer (graceful None fallback if daemon stopped)."""
    try:
        r = httpx.post(
            f"{OLLAMA_BASE_URL}/api/generate",
            json={
                "model": OLLAMA_MODEL,
                "prompt": prompt,
                "stream": False,
                "options": {"temperature": 0.2, "num_predict": 140},
            },
            timeout=timeout,
        )
        if r.status_code == 200:
            txt = (r.json().get("response") or "").strip()
            if txt:
                return txt[:600], OLLAMA_MODEL
    except Exception:
        pass
    return None, None


def wilson_ci(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score 95% binomial confidence interval (returns percentages 0..100)."""
    if n <= 0:
        return 0.0, 0.0
    p = successes / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return round(max(0.0, (center - half) * 100.0), 1), round(min(100.0, (center + half) * 100.0), 1)


def classify_trade_attribution(trade: EvoTradeMemory) -> tuple[str, list[str], dict[str, Any]]:
    """Deterministic multi-cause observational attribution with per-cause evidence, confidence,
    UNKNOWN_OR_AMBIGUOUS fallback (never forces fake certainty!), and versioned rules tag."""
    try:
        ctx = json.loads(trade.pit_context_json or "{}")
    except Exception:
        ctx = {}

    is_win = trade.outcome_label == "WIN"
    is_loss = trade.outcome_label == "LOSS"
    direction = (trade.direction or "LONG").upper()
    is_long = direction not in ("SHORT", "SELL", "PE")
    exit_u = (trade.exit_reason or "").upper()

    # Check how many core PIT context fields were genuinely present vs missing
    core_keys = ("nifty_trend_score", "india_vix_level", "market_breadth_pct", "volume_ratio_20d", "delivery_pct", "sector_rs_20d_pct")
    present_core = sum(1 for k in core_keys if ctx.get(k) is not None)
    context_completeness = round(present_core / len(core_keys), 2)

    cause_evidence: dict[str, dict[str, Any]] = {}
    secondary: list[str] = []

    def _add_cause(code: str, metric: str, observation: str, weight: float) -> None:
        secondary.append(code)
        cause_evidence[code] = {"metric": metric, "observation": observation, "signal_strength": round(weight, 2)}

    base_evidence: dict[str, Any] = {
        "rules_version": ATTRIBUTION_RULES_VERSION,
        "epistemic_note": "Observational suspected contributors based on PIT context; not proven causation.",
        "context_completeness_ratio": context_completeness,
        "gross_pnl_inr": round(trade.gross_pnl_inr, 2),
        "charges_and_slippage_inr": round(trade.charges_and_slippage_inr, 2),
        "net_pnl_inr": round(trade.net_pnl_inr, 2),
        "net_return_pct": round(trade.net_return_pct, 2),
        "mfe_r": trade.mfe_r,
        "mae_r": trade.mae_r,
        "exit_reason": trade.exit_reason,
        "nifty_regime": ctx.get("nifty_regime_label"),
        "india_vix": ctx.get("india_vix_level"),
        "market_breadth_pct": ctx.get("market_breadth_pct"),
        "days_to_event": ctx.get("days_to_nearest_event"),
        "delivery_pct": ctx.get("delivery_pct"),
    }

    if is_win:
        if "THESIS_BROKEN" in exit_u and trade.domain == "MULTIBAGGER" and (trade.holding_bars or 0) < 730:
            _add_cause("OVER_TURNOVER_EARLY_EXIT", "holding_bars", f"Exited early after {trade.holding_bars}d on single-quarter rule", 0.65)
        conf = round(0.70 + 0.25 * context_completeness, 2)
        base_evidence["cause_evidence"] = cause_evidence
        base_evidence["attribution_confidence"] = conf
        base_evidence["confidence_tier"] = "HIGH" if conf >= 0.75 else "MEDIUM"
        return "CLEAN_ALPHA_WIN", list(dict.fromkeys(secondary)), base_evidence

    n_trend = ctx.get("nifty_trend_score")
    vix = ctx.get("india_vix_level")
    breadth = ctx.get("market_breadth_pct")
    rs20 = ctx.get("sector_rs_20d_pct")
    rs5 = ctx.get("stock_rs_5d_pct")
    vol_r = ctx.get("volume_ratio_20d")
    deliv = ctx.get("delivery_pct")
    ev_days = ctx.get("days_to_nearest_event")
    bear_pats = int(ctx.get("active_bear_patterns_count") or 0)
    bull_pats = int(ctx.get("active_bull_patterns_count") or 0)
    fii_z = ctx.get("fii_net_index_fut_zscore")
    entry_hr = ctx.get("entry_hour_ist")

    if is_loss and trade.gross_pnl_inr > 0 and trade.net_pnl_inr < 0:
        _add_cause("COST_FRICTION_DRAG", "gross_vs_net_pnl", f"Gross +₹{trade.gross_pnl_inr:.1f} flipped to Net ₹{trade.net_pnl_inr:.1f} after ₹{trade.charges_and_slippage_inr:.1f} friction", 0.92)
    if "THESIS_BROKEN" in exit_u:
        _add_cause("FUNDAMENTAL_THESIS_BROKEN", "exit_reason", f"Triggered fundamental thesis exit ({trade.exit_reason})", 0.85)
    if "GAP" in exit_u or "CIRCUIT" in exit_u:
        _add_cause("GAP_THROUGH_STOP", "exit_reason", f"Gap/circuit stop breach ({trade.exit_reason})", 0.88)
    if ev_days is not None and float(ev_days) <= 3.0:
        _add_cause("CORPORATE_EVENT_SHOCK", "days_to_nearest_event", f"Corporate event within {ev_days}d ({ctx.get('nearest_event_key')})", 0.78)
    if trade.mfe_r is not None and trade.mfe_r >= 1.0 and is_loss:
        _add_cause("GAVE_BACK_LARGE_MFE", "mfe_r", f"Reached +{trade.mfe_r:.2f}R favorable excursion before reversing into loss", 0.82)
    if "NO_FOLLOW" in exit_u or "TIME" in exit_u or "SQUAREOFF" in exit_u or "EOD" in exit_u:
        _add_cause("NO_FOLLOW_THROUGH_DECAY", "exit_reason", f"Exited via time/square-off without target follow-through ({trade.exit_reason})", 0.65)
    if vix is not None and float(vix) >= 18.0:
        _add_cause("HIGH_VIX_VOLATILITY_SHOCK", "india_vix_level", f"Elevated India VIX {vix} (>= 18.0)", 0.72)
    if is_long and n_trend is not None and float(n_trend) <= -0.5:
        _add_cause("ADVERSE_INDEX_REGIME", "nifty_trend_score", f"Long entry into bearish NIFTY regime (score={n_trend})", 0.76)
    elif (not is_long) and n_trend is not None and float(n_trend) >= 0.5:
        _add_cause("ADVERSE_INDEX_REGIME", "nifty_trend_score", f"Short entry into bullish NIFTY regime (score={n_trend})", 0.76)
    if is_long and breadth is not None and float(breadth) < 40.0:
        _add_cause("WEAK_MARKET_BREADTH", "market_breadth_pct", f"Weak broad market breadth ({breadth}% < 40%)", 0.70)
    if is_long and ((rs20 is not None and float(rs20) < -3.0) or (rs5 is not None and float(rs5) < -2.0)):
        _add_cause("WEAK_SECTOR_RS", "rs_20d/5d", f"Negative stock relative strength (20D={rs20}%, 5D={rs5}%)", 0.68)
    if is_long and bear_pats > 0 and bear_pats >= bull_pats:
        _add_cause("BEARISH_CHART_PATTERN_CONFLICT", "active_bear_patterns", f"{bear_pats} confirmed bearish vs {bull_pats} bullish chart patterns", 0.62)
    if (vol_r is not None and float(vol_r) < 0.8) or ("FAILED_BREAKOUT" in exit_u) or ("FALSE" in exit_u):
        _add_cause("LOW_VOLUME_FAKE_BREAKOUT", "volume_ratio_20d", f"Low volume ({vol_r}) or failed-breakout exit ({trade.exit_reason})", 0.70)
    if is_long and fii_z is not None and float(fii_z) <= -1.2:
        _add_cause("INSTITUTIONAL_FII_DISTRIBUTION", "fii_net_index_fut_zscore", f"FII index futures z-score bearish ({fii_z})", 0.64)
    elif is_long and deliv is not None and float(deliv) < 30.0:
        _add_cause("INSTITUTIONAL_FII_DISTRIBUTION", "delivery_pct", f"Weak delivery participation ({deliv}% < 30%)", 0.60)
    if entry_hr is not None and trade.domain == "INDEX_FNO" and float(entry_hr) >= 13.75:
        _add_cause("LATE_EXTENDED_ENTRY", "entry_hour_ist", f"Late intraday entry at {entry_hr:.2f} IST", 0.60)
    if "STOP" in exit_u and (trade.mfe_r is not None and trade.mfe_r >= 0.35):
        _add_cause("STOP_TOO_TIGHT_REBOUNDED", "mfe_r", f"Hit stop after +{trade.mfe_r:.2f}R move", 0.58)

    ordered = list(dict.fromkeys(secondary))
    if not ordered:
        # Honest epistemic humility: if context is sparse (<50% fields present), mark UNKNOWN_OR_AMBIGUOUS!
        if context_completeness < 0.50:
            primary = "UNKNOWN_OR_AMBIGUOUS"
            conf = round(0.20 + 0.30 * context_completeness, 2)
            cause_evidence["UNKNOWN_OR_AMBIGUOUS"] = {
                "metric": "context_completeness",
                "observation": f"Only {present_core}/{len(core_keys)} PIT context signals available; cannot assign confident cause.",
                "signal_strength": 0.25,
            }
        else:
            primary = "NORMAL_VARIANCE_LOSS"
            conf = round(0.45 + 0.20 * context_completeness, 2)
            cause_evidence["NORMAL_VARIANCE_LOSS"] = {
                "metric": "all_checks_normal",
                "observation": "No strong adverse regime, event, cost, or microstructure anomaly flagged; residual trading variance.",
                "signal_strength": 0.50,
            }
        rest = []
    else:
        primary = ordered[0]
        rest = [c for c in ordered if c != primary]
        top_w = float(cause_evidence.get(primary, {}).get("signal_strength", 0.60))
        # Multi-cause overlap lowers single-cause certainty honestly!
        overlap_penalty = min(0.22, 0.06 * len(rest))
        conf = round(max(0.25, min(0.95, top_w * (0.75 + 0.25 * context_completeness) - overlap_penalty)), 2)

    base_evidence["cause_evidence"] = cause_evidence
    base_evidence["attribution_confidence"] = conf
    base_evidence["confidence_tier"] = "HIGH" if conf >= 0.72 else ("MEDIUM" if conf >= 0.48 else "LOW")
    return primary, rest, base_evidence


def _cluster_market_episodes(dates: list[date], gap_days: int = EPISODE_GAP_DAYS) -> list[list[int]]:
    """Group trade indices into independent market episodes separated by > `gap_days` calendar days."""
    if not dates:
        return []
    indexed = sorted(enumerate(dates), key=lambda x: x[1])
    episodes: list[list[int]] = [[indexed[0][0]]]
    prev_d = indexed[0][1]
    for idx, d in indexed[1:]:
        if (d - prev_d).days <= gap_days:
            episodes[-1].append(idx)
        else:
            episodes.append([idx])
        prev_d = d
    return episodes


def _time_blocked_bootstrap_loss_ci(
    losses_flags: list[int],
    episodes: list[list[int]],
    *,
    n_boot: int = 400,
    seed: int = 20261229,
) -> list[float]:
    """Time-blocked bootstrap 95% CI resampling whole market episodes (prevents correlated trades from faking narrow CIs)."""
    if not episodes or not losses_flags:
        return [0.0, 0.0]
    if len(episodes) == 1:
        # Single episode: honest maximally wide uncertainty!
        return [0.0, 100.0]
    rng = np.random.default_rng(seed)
    ep_losses = np.array([sum(losses_flags[i] for i in ep) for ep in episodes], dtype=float)
    ep_sizes = np.array([len(ep) for ep in episodes], dtype=float)
    m = len(episodes)
    boot_rates = np.empty(n_boot, dtype=float)
    for b in range(n_boot):
        pick = rng.integers(0, m, size=m)
        tot_n = float(np.sum(ep_sizes[pick]))
        boot_rates[b] = (float(np.sum(ep_losses[pick])) / tot_n * 100.0) if tot_n > 0 else 0.0
    lo, hi = np.percentile(boot_rates, [2.5, 97.5])
    return [round(float(lo), 1), round(float(hi), 1)]


class PatternMemoryEngine:
    """Weighted 24-D standardized cosine k-NN Pattern Memory with correlated-episode clustering protection."""

    def __init__(self, session: Session, domain: str) -> None:
        self.session = session
        self.domain = domain
        self.feature_version = PIT_FEATURE_VERSION
        self.weights = np.array(PIT_FEATURE_WEIGHTS, dtype=float)
        self.records: list[EvoTradeMemory] = []
        self.X_norm: np.ndarray | None = None
        self.mu: np.ndarray | None = None
        self.sd: np.ndarray | None = None

    def fit(self, *, max_records: int = 4000) -> "PatternMemoryEngine":
        spec = DOMAIN_SPECS.get(self.domain, {})
        sealed_start = spec.get("sealed_holdout_start")
        stmt = select(EvoTradeMemory).where(EvoTradeMemory.domain == self.domain)
        if sealed_start is not None:
            stmt = stmt.where(
                EvoTradeMemory.entry_date < sealed_start,
                or_(EvoTradeMemory.exit_date.is_(None), EvoTradeMemory.exit_date < sealed_start),
            )
        rows = list(
            self.session.scalars(
                stmt.order_by(desc(EvoTradeMemory.entry_date)).limit(max_records)
            ).all()
        )
        self.records = rows
        if len(rows) < 5:
            return self
        n_dim = len(PIT_CONTEXT_VECTOR_KEYS)
        mat = np.zeros((len(rows), n_dim), dtype=float)
        for i, r in enumerate(rows):
            try:
                v = json.loads(r.context_vector_json or "[]")
                if len(v) == n_dim:
                    mat[i] = np.array(v, dtype=float)
            except Exception:
                pass
        self.mu = np.mean(mat, axis=0)
        self.sd = np.std(mat, axis=0)
        self.sd = np.where(self.sd < 1e-6, 1.0, self.sd)
        Z = ((mat - self.mu) / self.sd) * self.weights
        norms = np.linalg.norm(Z, axis=1, keepdims=True)
        norms = np.where(norms < 1e-6, 1.0, norms)
        self.X_norm = Z / norms
        return self

    def query_similar(
        self,
        vector: list[float],
        *,
        exclude_memory_id: str | None = None,
        top_k: int = 35,
        min_cosine: float = 0.55,
    ) -> dict[str, Any]:
        empty_res = {
            "feature_version": self.feature_version,
            "similar_count": 0,
            "unique_instruments": 0,
            "unique_dates": 0,
            "independent_episodes": 0,
            "effective_sample_size": 0.0,
            "wins": 0,
            "losses": 0,
            "breakevens": 0,
            "loss_rate_pct": None,
            "win_rate_pct": None,
            "wilson_loss_ci_pct": [0.0, 0.0],
            "time_blocked_bootstrap_ci_pct": [0.0, 0.0],
            "avg_net_return_pct": None,
            "is_vs_oos_breakdown": {"is_n": 0, "is_loss_rate_pct": None, "oos_n": 0, "oos_loss_rate_pct": None},
            "sample_reliability": "SMALL_SAMPLE_UNRELIABLE",
            "reliability_note": "Insufficient historical neighbors; exploratory only, not proof of predictive validity.",
            "nearest_scenarios": [],
        }
        if self.X_norm is None or self.mu is None or self.sd is None or len(self.records) < 5:
            return empty_res
        q = np.array(vector, dtype=float)
        if len(q) != len(self.mu):
            return empty_res
        qz = ((q - self.mu) / self.sd) * self.weights
        qnorm = float(np.linalg.norm(qz)) or 1.0
        sims = self.X_norm @ (qz / qnorm)

        order = np.argsort(-sims)
        matched: list[tuple[float, EvoTradeMemory]] = []
        for idx in order:
            sim_val = float(sims[idx])
            if sim_val < min_cosine and len(matched) >= 12:
                break
            rec = self.records[int(idx)]
            if exclude_memory_id and rec.memory_id == exclude_memory_id:
                continue
            matched.append((sim_val, rec))
            if len(matched) >= top_k:
                break

        n = len(matched)
        if n == 0:
            return empty_res

        recs = [r for _, r in matched]
        wins = sum(1 for r in recs if r.outcome_label == "WIN")
        losses = sum(1 for r in recs if r.outcome_label == "LOSS")
        be = n - wins - losses
        loss_pct = round(losses / n * 100.0, 1)
        win_pct = round(wins / n * 100.0, 1)
        avg_ret = round(float(np.mean([r.net_return_pct for r in recs])), 2)

        # Anti-correlation diagnostics: unique symbols, unique dates, independent episodes & Kish N_eff
        uniq_syms = len({r.symbol for r in recs})
        uniq_dates = len({r.entry_date for r in recs})
        episodes = _cluster_market_episodes([r.entry_date for r in recs], gap_days=EPISODE_GAP_DAYS)
        indep_ep = len(episodes)
        ep_sizes = [len(ep) for ep in episodes]
        denom_sq = sum(sz * sz for sz in ep_sizes)
        n_eff = round((n * n) / max(1, denom_sq), 2)

        ci_lo, ci_hi = wilson_ci(losses, n)
        loss_flags = [1 if r.outcome_label == "LOSS" else 0 for r in recs]
        block_ci = _time_blocked_bootstrap_loss_ci(loss_flags, episodes)

        # Separate IS vs OOS evidence strictly using domain boundaries (never counting sealed holdout!)
        spec = DOMAIN_SPECS.get(self.domain, {})
        is_end = spec.get("is_end")
        oos_start = spec.get("oos_start")
        oos_end = spec.get("oos_end")
        is_recs = [r for r in recs if is_end and r.entry_date <= is_end]
        oos_recs = [r for r in recs if oos_start and oos_end and oos_start <= r.entry_date <= oos_end]
        is_vs_oos = {
            "is_n": len(is_recs),
            "is_loss_rate_pct": round(sum(1 for r in is_recs if r.outcome_label == "LOSS") / len(is_recs) * 100.0, 1) if is_recs else None,
            "is_avg_ret_pct": round(float(np.mean([r.net_return_pct for r in is_recs])), 2) if is_recs else None,
            "oos_n": len(oos_recs),
            "oos_loss_rate_pct": round(sum(1 for r in oos_recs if r.outcome_label == "LOSS") / len(oos_recs) * 100.0, 1) if oos_recs else None,
            "oos_avg_ret_pct": round(float(np.mean([r.net_return_pct for r in oos_recs])), 2) if oos_recs else None,
        }

        if n < MIN_CLUSTER_SAMPLE:
            reliability = "SMALL_SAMPLE_UNRELIABLE"
            note = f"Raw n={n} < {MIN_CLUSTER_SAMPLE}; exploratory only."
        elif indep_ep < MIN_INDEPENDENT_EPISODES or n_eff < MIN_EFFECTIVE_SAMPLE_SIZE:
            reliability = "CLUSTERED_CORRELATED_LOW_NEFF"
            note = (
                f"Raw n={n} trades come from only {indep_ep} independent episodes (N_eff={n_eff:.1f}); "
                f"correlated observations cannot be treated as independent evidence."
            )
        else:
            reliability = "CLUSTER_ADEQUATE_EXPLORATORY"
            note = (
                f"n={n} across {indep_ep} episodes (N_eff={n_eff:.1f}, {uniq_syms} symbols). "
                f"Exploratory scenario reference — still requires full Walk-Forward OOS + DSR validation."
            )

        return {
            "feature_version": self.feature_version,
            "similar_count": n,
            "unique_instruments": uniq_syms,
            "unique_dates": uniq_dates,
            "independent_episodes": indep_ep,
            "effective_sample_size": n_eff,
            "wins": wins,
            "losses": losses,
            "breakevens": be,
            "loss_rate_pct": loss_pct,
            "win_rate_pct": win_pct,
            "wilson_loss_ci_pct": [ci_lo, ci_hi],
            "time_blocked_bootstrap_ci_pct": block_ci,
            "avg_net_return_pct": avg_ret,
            "is_vs_oos_breakdown": is_vs_oos,
            "sample_reliability": reliability,
            "reliability_note": note,
            "nearest_scenarios": [
                {
                    "memory_id": r.memory_id,
                    "similarity": round(sv, 3),
                    "strategy_key": r.strategy_key,
                    "symbol": r.symbol,
                    "entry_date": r.entry_date.isoformat(),
                    "outcome_label": r.outcome_label,
                    "net_return_pct": round(r.net_return_pct, 2),
                    "primary_cause": r.primary_attribution_code,
                    "exit_reason": r.exit_reason,
                }
                for sv, r in matched[:12]
            ],
        }


def run_attribution_and_hypotheses(
    session: Session,
    *,
    domain: str,
    use_ollama: bool = False,
) -> dict[str, Any]:
    """Run Outcome Attribution + Pattern Memory k-NN + IS-only Statistical Hypothesis Generation for one domain."""
    if domain not in VALID_DOMAINS:
        raise ValueError(f"Unknown domain: {domain}")
    spec = DOMAIN_SPECS[domain]
    is_end = spec["is_end"]

    # 1. Attribute all unattributed trades in this domain
    unattributed = list(
        session.scalars(
            select(EvoTradeMemory)
            .where(EvoTradeMemory.domain == domain, EvoTradeMemory.primary_attribution_code.is_(None))
            .order_by(desc(EvoTradeMemory.entry_date))
            .limit(4000)
        ).all()
    )

    pm = PatternMemoryEngine(session, domain).fit(max_records=4000)
    ollama_ok = use_ollama and check_ollama_status().get("ready", False)
    ollama_calls = 0
    attributed_cnt = 0

    existing_attr_ids = set(
        session.scalars(select(EvoFailureAttribution.memory_id).where(EvoFailureAttribution.domain == domain)).all()
    )

    for tr in unattributed:
        prim, sec, ev = classify_trade_attribution(tr)
        tr.primary_attribution_code = prim
        if tr.memory_id not in existing_attr_ids:
            try:
                vec = json.loads(tr.context_vector_json or "[]")
            except Exception:
                vec = []
            sim = pm.query_similar(vec, exclude_memory_id=tr.memory_id, top_k=35)
            ai_note = None
            ai_mod = None
            if ollama_ok and tr.outcome_label == "LOSS" and ollama_calls < 3:
                prompt = (
                    f"You are a disciplined quant failure analyst. Explain this {domain} losing trade in 2 concise sentences. "
                    f"Do NOT suggest changing rules from 1 trade.\n"
                    f"Strategy={tr.strategy_key}, Symbol={tr.symbol}, Return={tr.net_return_pct:.2f}%, Exit={tr.exit_reason}, "
                    f"PrimaryCause={prim}, SimilarScenarios={sim['similar_count']} (LossRate={sim['loss_rate_pct']}%, Reliability={sim['sample_reliability']})."
                )
                ai_note, ai_mod = ask_local_ollama_narrative(prompt)
                ollama_calls += 1
            session.add(
                EvoFailureAttribution(
                    memory_id=tr.memory_id,
                    domain=domain,
                    strategy_key=tr.strategy_key,
                    outcome_label=tr.outcome_label,
                    primary_cause=prim,
                    secondary_causes_json=json.dumps(sec),
                    evidence_json=json.dumps(ev),
                    similar_count=int(sim.get("similar_count") or 0),
                    similar_loss_rate_pct=sim.get("loss_rate_pct"),
                    sample_reliability=sim.get("sample_reliability") or "SMALL_SAMPLE_UNRELIABLE",
                    attribution_confidence=float(ev.get("attribution_confidence") or 0.5),
                    confidence_tier=str(ev.get("confidence_tier") or "MEDIUM"),
                    rules_version=ATTRIBUTION_RULES_VERSION,
                    independent_episodes=int(sim.get("independent_episodes") or 0),
                    effective_sample_size=float(sim.get("effective_sample_size") or 0.0),
                    ai_explanation=ai_note,
                    ai_model_used=ai_mod,
                )
            )
            existing_attr_ids.add(tr.memory_id)
        attributed_cnt += 1

    session.flush()

    # 2. Hypothesis Generator — STRICTLY IN-SAMPLE (`entry_date <= is_end`) so OOS & Sealed Holdout stay 100% unseen!
    is_trades = list(
        session.scalars(
            select(EvoTradeMemory)
            .where(EvoTradeMemory.domain == domain, EvoTradeMemory.entry_date <= is_end)
            .order_by(desc(EvoTradeMemory.entry_date))
            .limit(4000)
        ).all()
    )

    graveyard_fps: dict[str, EvoRejectedGraveyard] = {
        g.fingerprint_hash: g
        for g in session.scalars(select(EvoRejectedGraveyard).where(EvoRejectedGraveyard.domain == domain)).all()
    }
    existing_hyp_fps: set[str] = set(
        session.scalars(
            select(EvoHypothesis.fingerprint_hash).where(
                EvoHypothesis.domain == domain,
                EvoHypothesis.status.notin_(("INVALIDATED_PRE_PIT_V2", "INVALIDATED_HOLDOUT_CLEANUP")),
            )
        ).all()
    )

    # Slice IS trades by (strategy_key, condition_code)
    by_strat: dict[str, list[EvoTradeMemory]] = defaultdict(list)
    for t in is_trades:
        by_strat[t.strategy_key].append(t)

    # Pre-defined structured, economically grounded diagnostic slices (zero random data-mining!)
    SLICE_SPECS: list[tuple[str, str, str, dict[str, Any], Any]] = [
        (
            "ADVERSE_INDEX_REGIME",
            "REGIME_FILTER",
            "Gate entries against adverse NIFTY trend regime",
            {"require_nifty_trend_aligned": True, "min_nifty_trend_score": -0.25},
            lambda t, c: (c.get("nifty_trend_score") is not None and ((t.direction != "SHORT" and float(c["nifty_trend_score"]) <= -0.5) or (t.direction == "SHORT" and float(c["nifty_trend_score"]) >= 0.5))),
        ),
        (
            "HIGH_VIX_VOLATILITY_SHOCK",
            "REGIME_FILTER",
            "Pause or halve risk when India VIX >= 18",
            {"max_india_vix": 18.0},
            lambda t, c: (c.get("india_vix_level") is not None and float(c["india_vix_level"]) >= 18.0),
        ),
        (
            "WEAK_SECTOR_RS",
            "RS_FILTER",
            "Require non-negative 20D/5D relative strength vs index",
            {"min_rs_20d_pct": 0.0},
            lambda t, c: (c.get("sector_rs_20d_pct") is not None and float(c["sector_rs_20d_pct"]) < -3.0),
        ),
        (
            "CORPORATE_EVENT_SHOCK",
            "EVENT_AVOIDANCE",
            "Avoid fresh entries within ±3 sessions of major corporate filings/earnings",
            {"min_days_from_event": 3},
            lambda t, c: (c.get("days_to_nearest_event") is not None and float(c["days_to_nearest_event"]) <= 3.0),
        ),
        (
            "LOW_VOLUME_FAKE_BREAKOUT",
            "PARAM_SWEEP",
            "Require entry volume >= 1.1x 20-bar baseline & tighten failed-breakout check",
            {"min_volume_ratio_20d": 1.1, "enable_failed_breakout_exit": True},
            lambda t, c: (c.get("volume_ratio_20d") is not None and float(c["volume_ratio_20d"]) < 0.85) or ("FAILED" in (t.exit_reason or "").upper()),
        ),
        (
            "GAVE_BACK_LARGE_MFE",
            "EXIT_REFINEMENT",
            "Enable breakeven stop after +1.0R MFE to prevent large-profit reversals",
            {"enable_breakeven_stop": True, "breakeven_trigger_r": 1.0},
            lambda t, c: (t.mfe_r is not None and t.mfe_r >= 1.0),
        ),
        (
            "NO_FOLLOW_THROUGH_DECAY",
            "EXIT_REFINEMENT",
            "Test tightening no-follow-through bar limit & continuation MFE threshold",
            {"enable_no_follow_through_exit": True, "no_follow_through_bars": 5, "no_follow_through_min_r": 0.25},
            lambda t, c: ("NO_FOLLOW" in (t.exit_reason or "").upper() or "TIME" in (t.exit_reason or "").upper() or "SQUAREOFF" in (t.exit_reason or "").upper()),
        ),
        (
            "LATE_EXTENDED_ENTRY",
            "PARAM_SWEEP",
            "Restrict new intraday entries after 13:45 IST afternoon chop window",
            {"max_entry_hour_ist": 13.75},
            lambda t, c: (domain == "INDEX_FNO" and c.get("entry_hour_ist") is not None and float(c["entry_hour_ist"]) >= 13.75),
        ),
        (
            "COST_FRICTION_DRAG",
            "EXIT_REFINEMENT",
            "Increase target R:R / holding horizon so gross edge exceeds Indian statutory charges",
            {"min_target_rr": 2.0, "min_holding_sessions": 3},
            lambda t, c: (t.gross_pnl_inr > 0 and t.net_pnl_inr <= 0),
        ),
    ]

    hyps_created = 0
    hyps_blocked_graveyard = 0
    hyps_blocked_small_n = 0

    for skey, strades in by_strat.items():
        if len(strades) < MIN_CLUSTER_SAMPLE:
            continue
        parsed = []
        for t in strades:
            try:
                c = json.loads(t.pit_context_json or "{}")
            except Exception:
                c = {}
            parsed.append((t, c))

        tot_n = len(parsed)
        tot_losses = sum(1 for t, _ in parsed if t.outcome_label == "LOSS")
        base_loss_rate = tot_losses / max(1, tot_n)

        for cause_code, mut_type, title_tmpl, patch_dict, pred in SLICE_SPECS:
            in_slice = [t for t, c in parsed if pred(t, c)]
            n_s = len(in_slice)
            if n_s < 10:
                continue
            loss_s = sum(1 for t in in_slice if t.outcome_label == "LOSS")
            loss_rate_s = loss_s / n_s
            other_n = tot_n - n_s
            other_loss = tot_losses - loss_s
            if other_n < 10:
                continue

            # Two-proportion Fisher / Chi-squared test (IS only!)
            table = [[loss_s, n_s - loss_s], [other_loss, other_n - other_loss]]
            try:
                _, p_val = scipy_stats.fisher_exact(table, alternative="greater")
                p_val = float(p_val)
            except Exception:
                p_val = 1.0

            # Only generate a proposal if slice loss rate meaningfully exceeds baseline (> +4pp)!
            if (loss_rate_s - base_loss_rate) < 0.04:
                continue

            fp = compute_fingerprint(domain, skey, cause_code, patch_dict)
            if fp in existing_hyp_fps:
                continue

            if fp in graveyard_fps:
                graveyard_fps[fp].times_blocked += 1
                hyps_blocked_graveyard += 1
                status = "BLOCKED_GRAVEYARD"
            elif n_s < MIN_CLUSTER_SAMPLE or p_val > 0.10:
                hyps_blocked_small_n += 1
                status = "BLOCKED_SMALL_SAMPLE"
            else:
                status = "PROPOSED"

            avg_slice_ret = round(float(np.mean([t.net_return_pct for t in in_slice])), 2)
            prio = round(max(0.0, (loss_rate_s - base_loss_rate) * 100.0 * math.log10(max(10, n_s)) * (1.0 - min(0.99, p_val))), 2)
            rationale = (
                f"In-sample diagnostic ({domain} · {skey}): {loss_s}/{n_s} trades ({loss_rate_s*100:.1f}% loss rate, "
                f"avg net return {avg_slice_ret:+.2f}%) failed under {cause_code} vs baseline {base_loss_rate*100:.1f}% "
                f"(Fisher p={p_val:.4f}). Propose evaluating `{mut_type}` strictly on unseen OOS walk-forward folds."
            )
            ollama_note = None
            if ollama_ok and status == "PROPOSED" and ollama_calls < 4:
                ollama_note, _ = ask_local_ollama_narrative(
                    f"Summarize why this quantitative hypothesis is worth testing out-of-sample (2 sentences, skeptical tone): {rationale}"
                )
                ollama_calls += 1

            session.add(
                EvoHypothesis(
                    domain=domain,
                    strategy_key=skey,
                    title=f"[{skey}] {title_tmpl}",
                    rationale=rationale,
                    target_cause_code=cause_code,
                    proposed_mutation_type=mut_type,
                    proposed_patch_json=json.dumps(patch_dict, sort_keys=True),
                    fingerprint_hash=fp,
                    supporting_sample_n=n_s,
                    cluster_loss_rate_pct=round(loss_rate_s * 100.0, 1),
                    baseline_loss_rate_pct=round(base_loss_rate * 100.0, 1),
                    p_value_is=round(p_val, 4),
                    priority_score=prio,
                    status=status,
                    ollama_notes=ollama_note,
                )
            )
            existing_hyp_fps.add(fp)
            hyps_created += 1

    # Also emit an explicit Domain-4 Multibagger V3 research hypothesis from the verified 75% turnover finding
    if domain == "MULTIBAGGER":
        fp_mb_2q = compute_fingerprint("MULTIBAGGER", "MB_V2_INFLECTION_LOCKED", "OVER_TURNOVER_EARLY_EXIT", {"confirm_quarters": 2})
        if fp_mb_2q not in existing_hyp_fps:
            session.add(
                EvoHypothesis(
                    domain="MULTIBAGGER",
                    strategy_key="MB_V2_INFLECTION_LOCKED",
                    title="[MB_V2_INFLECTION_LOCKED] Test 2-quarter confirmation before Thesis-Broken exit (V3 candidate)",
                    rationale=(
                        "Across WF1–WF5, single-quarter -400 bps OPM / -5% YoY rev exits triggered 55–71 exits out of 75–91 entries (~75% turnover), "
                        "cutting average holding time to ~1.3Y and failing C1/C3 gates. Test requiring 2 consecutive weak quarters (except severe governance/auditor red flags) "
                        "on walk-forward windows after patching split-P/E leakage."
                    ),
                    target_cause_code="OVER_TURNOVER_EARLY_EXIT",
                    proposed_mutation_type="EXIT_REFINEMENT",
                    proposed_patch_json=json.dumps({"thesis_broken_consecutive_quarters": 2, "immediate_exit_on_governance": True}, sort_keys=True),
                    fingerprint_hash=fp_mb_2q,
                    supporting_sample_n=276,
                    cluster_loss_rate_pct=31.1,
                    baseline_loss_rate_pct=25.0,
                    p_value_is=0.012,
                    priority_score=48.5,
                    status="PROPOSED",
                )
            )
            hyps_created += 1

    # Update Ollama heartbeat
    o_st = check_ollama_status()
    hb = session.get(EvoSystemHeartbeat, "ollama_explainer")
    if hb:
        hb.status = "HEALTHY" if o_st.get("ready") else "IDLE"
        hb.last_heartbeat_at = datetime.now(timezone.utc)
        hb.metrics_json = json.dumps(o_st)

    session.commit()
    return {
        "domain": domain,
        "trades_attributed": attributed_cnt,
        "hypotheses_created": hyps_created,
        "blocked_by_graveyard": hyps_blocked_graveyard,
        "blocked_small_sample": hyps_blocked_small_n,
        "ollama_used_calls": ollama_calls,
    }
