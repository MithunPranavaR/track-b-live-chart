"""Phase 3 Exact Decimal Fixed-Weight 100-Point Scoring & Preliminary Structural Risk Proxy (Sections 6–13).

Non-negotiable arithmetic rules:
- Uses `Decimal` for all score calculations and sums (zero binary floating-point drift).
- Category weights sum strictly to 100: 10 + 15 + 15 + 25 + 15 + 10 + 10 = 100.
- Before Phase 4 integration, Catalyst & Positioning (10 pts) is `PENDING_PHASE_4` (`available=0`, `unknown=10`).
- Provisional score is denominated out of available Phase 3 points (normally 90), NEVER scaled to 100.
- Final score (`final_score_out_of_100`) and `score_band` remain `None` until all 100 points resolve (Phase 4).
- Unknown inputs NEVER earn points and NEVER trigger N/A redistribution.
- Genuine `NOT_APPLICABLE` components redistribute ONLY proportionally within the SAME category.
- Parent-index proxy caps Sector/Peer category at 8/15.
- Percentiles use `average_rank_pct` across the FULL valid point-in-time selected universe (including rejected!).
- ZERO ATR in preliminary structural risk geometry.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from app.market_features.contracts import (
    AdRatioStatus,
    BenchmarkType,
    BreadthStatus,
    BreakoutState,
    BreakoutType,
    DeliveryState,
    MarketRegime,
    PriceStructureState,
)
from app.screening.config import Phase3Config
from app.screening.contracts import (
    ComponentStatus,
    ReasonRecord,
    ReasonSeverity,
    ScoreBand,
    ScoreStatus,
    make_reason,
)

Q4 = Decimal("0.0001")
Q2 = Decimal("0.01")


def _dec(v: Any) -> Decimal | None:
    if v is None:
        return None
    return Decimal(str(v))


def _q4(d: Decimal) -> Decimal:
    return d.quantize(Q4, rounding=ROUND_HALF_UP)


@dataclass
class ScoreComponentRecord:
    category_code: str
    component_code: str
    max_points: Decimal
    awarded_points: Decimal | None
    available_points: Decimal
    unknown_points: Decimal
    input_value: Any
    threshold: dict[str, Any]
    feature_snapshot_id: str | None
    component_status: str
    explanation_template_code: str
    method_version: str = "3.0.0"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("max_points", "awarded_points", "available_points", "unknown_points"):
            if d[k] is not None:
                d[k] = float(d[k])
        return d


def compute_average_rank_percentiles(values_by_key: dict[str, Decimal | None]) -> dict[str, Any]:
    """Deterministic pandas-equivalent `rank(pct=True, method='average')` over full valid population.

    For n valid sorted values, tied values share their average 1-based rank divided by n (0 < pct <= 1.0).
    """
    valid_items: list[tuple[str, Decimal]] = [
        (k, v) for k, v in values_by_key.items() if v is not None
    ]
    n = len(valid_items)
    if n == 0:
        return {"population_size": 0, "percentiles": {}, "method": "average_rank_pct"}

    # Sort ascending by value, then key for stability
    valid_items.sort(key=lambda x: (x[1], x[0]))

    pcts: dict[str, Decimal] = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and valid_items[j + 1][1] == valid_items[i][1]:
            j += 1
        # 1-based positions i+1 .. j+1 -> average rank = ((i + 1) + (j + 1)) / 2
        avg_rank = Decimal(i + j + 2) / Decimal("2")
        pct = _q4(avg_rank / Decimal(n))
        for idx in range(i, j + 1):
            pcts[valid_items[idx][0]] = pct
        i = j + 1

    return {"population_size": n, "percentiles": pcts, "method": "average_rank_pct"}


def compute_market_score(
    *,
    market_regime_snap: dict[str, Any] | None,
    universe_breadth_snap: dict[str, Any] | None,
    index_snaps_by_code: dict[str, dict[str, Any]],
    cfg: Phase3Config,
) -> dict[str, Any]:
    """Category 1: Overall Market Condition — 10 points (4 Nifty trend + 4 breadth + 2 cross-index)."""
    ms = cfg.market_score
    min_cov = Decimal(str(cfg.freshness.get("minimum_market_breadth_coverage_pct", 90)))
    regime_snap_id = (market_regime_snap or {}).get("snapshot_id")
    components: list[ScoreComponentRecord] = []

    # 1A. Nifty 50 trend state (4 pts)
    n_cfg = ms["nifty50_trend"]
    n_max = Decimal(str(n_cfg["max_points"]))
    regime = (market_regime_snap or {}).get("regime")
    pts_map = n_cfg.get("points_by_regime") or {}

    if not regime or regime == MarketRegime.DATA_INCOMPLETE.value or regime not in pts_map:
        components.append(ScoreComponentRecord(
            category_code="MARKET_CONDITION",
            component_code="nifty50_trend",
            max_points=n_max,
            awarded_points=None,
            available_points=Decimal("0"),
            unknown_points=n_max,
            input_value=regime,
            threshold=pts_map,
            feature_snapshot_id=regime_snap_id,
            component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="MARKET_REGIME_UNRESOLVED",
            method_version=cfg.version,
        ))
    else:
        pts = Decimal(str(pts_map[regime]))
        components.append(ScoreComponentRecord(
            category_code="MARKET_CONDITION",
            component_code="nifty50_trend",
            max_points=n_max,
            awarded_points=pts,
            available_points=n_max,
            unknown_points=Decimal("0"),
            input_value=regime,
            threshold=pts_map,
            feature_snapshot_id=regime_snap_id,
            component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=f"MARKET_REGIME_{regime}",
            method_version=cfg.version,
        ))

    # 1B. Selected-universe breadth (4 pts; coverage < 90% => UNKNOWN, never 0!)
    b_cfg = ms["breadth"]
    b_max = Decimal(str(b_cfg["max_points"]))
    b = universe_breadth_snap or {}
    cov = _dec(b.get("coverage_pct"))
    b_status = b.get("breadth_status")
    pct_abv20 = _dec(b.get("pct_above_ema20"))
    pct_abv_r20 = _dec(b.get("pct_above_rising_ema20"))
    ad_val = _dec(b.get("advance_decline_ratio"))
    ad_capped_bullish = b.get("ad_ratio_status") == AdRatioStatus.NO_DECLINES_CAPPED.value

    if not b or cov is None or cov < min_cov or b_status != BreadthStatus.AVAILABLE.value or pct_abv20 is None:
        components.append(ScoreComponentRecord(
            category_code="MARKET_CONDITION",
            component_code="selected_universe_breadth",
            max_points=b_max,
            awarded_points=None,
            available_points=Decimal("0"),
            unknown_points=b_max,
            input_value={"coverage_pct": float(cov) if cov is not None else None, "breadth_status": b_status},
            threshold={"min_coverage_pct": float(min_cov)},
            feature_snapshot_id=b.get("snapshot_id"),
            component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="BREADTH_COVERAGE_BELOW_MIN",
            method_version=cfg.version,
        ))
    else:
        pct20_100 = pct_abv20 * Decimal("100")
        pct_r20_100 = (pct_abv_r20 * Decimal("100")) if pct_abv_r20 is not None else pct20_100
        full_p = Decimal(str(b_cfg.get("full_points_above_20ema_pct", 60)))
        full_ad = Decimal(str(b_cfg.get("full_points_ad_ratio", 1.5)))
        part_p = Decimal(str(b_cfg.get("partial_points_above_20ema_pct", 50)))
        part_ad = Decimal(str(b_cfg.get("partial_points_ad_ratio", 1.0)))
        zero_p = Decimal(str(b_cfg.get("zero_points_below_20ema_pct", 40)))
        zero_ad = Decimal(str(b_cfg.get("zero_points_ad_ratio", 0.67)))

        if pct_r20_100 >= full_p and (ad_capped_bullish or (ad_val is not None and ad_val >= full_ad)):
            b_pts = Decimal("4")
            tpl = "BREADTH_STRONG"
        elif pct20_100 >= part_p and (ad_capped_bullish or (ad_val is not None and ad_val >= part_ad)):
            b_pts = Decimal("3")
            tpl = "BREADTH_CONSTRUCTIVE"
        elif pct20_100 < zero_p or (not ad_capped_bullish and ad_val is not None and ad_val < zero_ad):
            b_pts = Decimal("0")
            tpl = "BREADTH_WEAK"
        else:
            b_pts = Decimal("1")
            tpl = "BREADTH_MIXED"

        components.append(ScoreComponentRecord(
            category_code="MARKET_CONDITION",
            component_code="selected_universe_breadth",
            max_points=b_max,
            awarded_points=b_pts,
            available_points=b_max,
            unknown_points=Decimal("0"),
            input_value={
                "pct_above_ema20": float(pct20_100),
                "pct_above_rising_ema20": float(pct_r20_100),
                "ad_ratio": float(ad_val) if ad_val is not None else "NO_DECLINES_CAPPED",
                "valid_count": b.get("valid_constituent_count"),
                "expected_count": b.get("expected_constituent_count"),
                "coverage_pct": float(cov),
            },
            threshold={"full_pct": float(full_p), "full_ad": float(full_ad), "part_pct": float(part_p), "part_ad": float(part_ad)},
            feature_snapshot_id=b.get("snapshot_id"),
            component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=tpl,
            method_version=cfg.version,
        ))

    # 1C. Cross-index confirmation (2 pts: >=6 of 10 above rising 20 EMA = 2; 4-5 = 1; <=3 = 0)
    ci_cfg = ms["cross_index_confirmation"]
    ci_max = Decimal(str(ci_cfg["max_points"]))
    valid_idx_cnt = sum(1 for ix in index_snaps_by_code.values() if ix.get("close_above_ema20") is not None and ix.get("ema20_rising_5d") is not None)
    abv_rising_cnt = sum(1 for ix in index_snaps_by_code.values() if ix.get("close_above_ema20") is True and ix.get("ema20_rising_5d") is True)
    if valid_idx_cnt < 7:
        components.append(ScoreComponentRecord(
            category_code="MARKET_CONDITION",
            component_code="cross_index_confirmation",
            max_points=ci_max,
            awarded_points=None,
            available_points=Decimal("0"),
            unknown_points=ci_max,
            input_value={"valid_indices": valid_idx_cnt, "above_rising_ema20": abv_rising_cnt},
            threshold={"total_indices": 10},
            feature_snapshot_id=regime_snap_id,
            component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="CROSS_INDEX_DATA_INCOMPLETE",
            method_version=cfg.version,
        ))
    else:
        full_i = int(ci_cfg.get("full_points_indices_above_rising_20ema", 6))
        part_i = int(ci_cfg.get("partial_points_indices_above_rising_20ema", 4))
        ci_pts = Decimal("2") if abv_rising_cnt >= full_i else (Decimal("1") if abv_rising_cnt >= part_i else Decimal("0"))
        components.append(ScoreComponentRecord(
            category_code="MARKET_CONDITION",
            component_code="cross_index_confirmation",
            max_points=ci_max,
            awarded_points=ci_pts,
            available_points=ci_max,
            unknown_points=Decimal("0"),
            input_value={"above_rising_ema20_count": abv_rising_cnt, "valid_indices": valid_idx_cnt, "total_indices": 10},
            threshold={"full": full_i, "partial": part_i},
            feature_snapshot_id=regime_snap_id,
            component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=f"CROSS_INDEX_{abv_rising_cnt}_OF_10",
            method_version=cfg.version,
        ))

    earned = sum((c.awarded_points or Decimal("0") for c in components), Decimal("0"))
    avail = sum((c.available_points for c in components), Decimal("0"))
    unk = sum((c.unknown_points for c in components), Decimal("0"))

    return {
        "regime": regime or MarketRegime.DATA_INCOMPLETE.value,
        "earned_points": earned,
        "available_points": avail,
        "unknown_points": unk,
        "max_points": Decimal(str(ms["max_points"])),
        "components": components,
    }


def compute_preliminary_structural_risk(
    *,
    feature_snap: dict[str, Any] | None,
    reference_levels: list[dict[str, Any]],
    cfg: Phase3Config,
) -> dict[str, Any]:
    """Deterministic preliminary structural risk/reward geometry (Section 11.1 — ZERO ATR, NOT final Phase 5 stop!).

    Deterministic reference entry: finalized breakout close (`adjusted_close`).
    Deterministic structural invalidation anchor:
      1. Breakout reference level minus breakout buffer (if below entry & positive risk)
      2. Else nearest confirmed lower reference (`CONFIRMED_SWING_LOW` / `PREV_WEEK_LOW` / `PRIOR_20D_LOW`) below entry.
    Deterministic upside room: `NEXT_OVERHEAD_REFERENCE` strictly above entry.
    """
    liq_cfg = cfg.liquidity_risk_score
    sd_cfg = liq_cfg["preliminary_structural_stop_distance"]
    rr_cfg = liq_cfg["preliminary_reward_risk"]

    min_stop_pct = Decimal(str(sd_cfg.get("min_pct", 0.35)))
    max_stop_pct = Decimal(str(sd_cfg.get("max_pct", 2.50)))
    min_r = Decimal(str(rr_cfg.get("minimum_candidate_R", 1.5)))
    full_r = Decimal(str(rr_cfg.get("full_points_min_R", 2.0)))
    buf_pct = Decimal(str(cfg.setup_filters.get("breakout_buffer_pct", 0.10)))

    f = feature_snap or {}
    entry = _dec(f.get("adjusted_close"))
    tick = _dec(f.get("tick_size")) or Decimal("0.05")
    bk_ref = _dec(f.get("breakout_reference_level"))

    if entry is None or entry <= 0:
        return {
            "status": "UNAVAILABLE",
            "use_atr": False,
            "is_final_trade_plan": False,
            "reference_entry_price": None,
            "structural_invalidation_price": None,
            "invalidation_method": None,
            "stop_distance_pct": None,
            "stop_distance_feasible": False,
            "next_overhead_reference_price": None,
            "preliminary_r": None,
            "reward_feasible": False,
        }

    # Deterministic structural invalidation anchor (never picks whichever makes R look better!)
    inv_price: Decimal | None = None
    inv_method: str | None = None
    inv_date: str | None = None

    if bk_ref is not None and bk_ref < entry:
        buf = max(tick, bk_ref * (buf_pct / Decimal("100")))
        cand = bk_ref - buf
        if Decimal("0") < cand < entry:
            inv_price = _q4(cand)
            inv_method = "BREAKOUT_LEVEL_FAILURE_THRESHOLD"

    if inv_price is None:
        # Fallback: nearest lower confirmed reference strictly below entry
        lower_priority = ("CONFIRMED_SWING_LOW", "PREV_WEEK_LOW", "PRIOR_20D_LOW", "NEAREST_LOWER_REFERENCE")
        for ltype in lower_priority:
            match = next(
                (lv for lv in reference_levels if lv.get("level_type") == ltype and _dec(lv.get("adjusted_price")) is not None and _dec(lv.get("adjusted_price")) < entry),
                None,
            )
            if match is not None:
                inv_price = _q4(_dec(match["adjusted_price"]))
                inv_method = f"STRUCTURAL_LOWER_REF:{ltype}"
                inv_date = match.get("reference_date")
                break

    stop_dist_pct: Decimal | None = None
    risk_per_share: Decimal | None = None
    stop_feasible = False
    if inv_price is not None and inv_price < entry:
        risk_per_share = _q4(entry - inv_price)
        stop_dist_pct = _q4((risk_per_share / entry) * Decimal("100"))
        stop_feasible = min_stop_pct <= stop_dist_pct <= max_stop_pct

    # Next overhead reference strictly above entry
    overhead_lv = next(
        (lv for lv in reference_levels if lv.get("level_type") == "NEXT_OVERHEAD_REFERENCE" and _dec(lv.get("adjusted_price")) is not None and _dec(lv.get("adjusted_price")) > entry),
        None,
    )
    overhead_price = _q4(_dec(overhead_lv["adjusted_price"])) if overhead_lv else None
    prelim_r: Decimal | None = None
    reward_feasible = False

    if overhead_price is not None and risk_per_share is not None and risk_per_share > 0:
        reward_per_share = overhead_price - entry
        prelim_r = _q4(reward_per_share / risk_per_share)
        reward_feasible = prelim_r >= min_r

    return {
        "status": "AVAILABLE" if (stop_dist_pct is not None and prelim_r is not None) else "PARTIAL",
        "use_atr": False,
        "is_final_trade_plan": False,
        "disclaimer": "Preliminary screening risk geometry only (NO ATR). Final live entry, stop-loss, target and position sizing belong to Phase 5.",
        "reference_entry_price": float(entry),
        "reference_entry_method": "FINALIZED_BREAKOUT_CLOSE_V3",
        "structural_invalidation_price": float(inv_price) if inv_price is not None else None,
        "invalidation_method": inv_method,
        "invalidation_reference_date": inv_date,
        "stop_distance_pct": float(stop_dist_pct) if stop_dist_pct is not None else None,
        "stop_distance_bounds_pct": [float(min_stop_pct), float(max_stop_pct)],
        "stop_distance_feasible": stop_feasible,
        "next_overhead_reference_price": float(overhead_price) if overhead_price is not None else None,
        "next_overhead_source": overhead_lv.get("source_window") if overhead_lv else None,
        "preliminary_r": float(prelim_r) if prelim_r is not None else None,
        "minimum_candidate_r": float(min_r),
        "full_points_r": float(full_r),
        "reward_feasible": reward_feasible,
    }


def compute_stock_score_ledger(
    *,
    security_key: str,
    feature_snap: dict[str, Any] | None,
    market_score_bundle: dict[str, Any],
    benchmark_info: dict[str, Any] | None,
    universe_percentiles: dict[str, Any],
    spread_pct: Decimal | None,
    spread_status: str,
    preliminary_risk: dict[str, Any],
    cfg: Phase3Config,
    scan_session_iso: str,
    delivery_applicable: bool = True,
    phase4_inputs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute exact Decimal 100-point score ledger across all 7 categories with component audit trail."""
    f = feature_snap or {}
    snap_id = f.get("snapshot_id")
    components: list[ScoreComponentRecord] = list(market_score_bundle["components"])
    extra_reasons: list[ReasonRecord] = []

    # =========================================================================
    # Category 2: Sector / Peer Strength — 15 points (capped at 8 if PARENT_INDEX_PROXY!)
    # =========================================================================
    sp_cfg = cfg.sector_peer_score
    btype = str(f.get("benchmark_type") or BenchmarkType.NONE.value)
    bcode = f.get("benchmark_code")
    is_proxy = bool(f.get("benchmark_is_proxy")) or btype == BenchmarkType.PARENT_INDEX_PROXY.value
    bi = benchmark_info or {}

    cat2_comps: list[ScoreComponentRecord] = []

    # 2A. Benchmark 5D excess vs Nifty 50 (7 pts)
    b_ex_cfg = sp_cfg["benchmark_excess_5d"]
    b_ex_max = Decimal(str(b_ex_cfg["max_points"]))
    b_rs5 = _dec(bi.get("rs_vs_nifty_5d"))
    b_pct = (universe_percentiles.get("benchmark_rs_5d", {}).get("percentiles") or {}).get(bcode) if bcode else None

    if b_rs5 is None:
        cat2_comps.append(ScoreComponentRecord(
            category_code="SECTOR_PEER_STRENGTH", component_code="benchmark_excess_5d",
            max_points=b_ex_max, awarded_points=None, available_points=Decimal("0"), unknown_points=b_ex_max,
            input_value=None, threshold={"top_quartile": 0.75, "second_quartile": 0.50},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="BENCHMARK_EXCESS_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        if b_rs5 <= Decimal("0"):
            pts = Decimal(str(b_ex_cfg.get("nonpositive_points", 0)))
            tpl = "BENCHMARK_UNDERPERFORMED_NIFTY"
        elif b_pct is not None and b_pct >= Decimal("0.75"):
            pts = Decimal(str(b_ex_cfg.get("top_quartile_points", 7)))
            tpl = "BENCHMARK_TOP_QUARTILE"
        elif b_pct is not None and b_pct >= Decimal("0.50"):
            pts = Decimal(str(b_ex_cfg.get("second_quartile_points", 5)))
            tpl = "BENCHMARK_SECOND_QUARTILE"
        else:
            pts = Decimal(str(b_ex_cfg.get("positive_below_median_points", 3)))
            tpl = "BENCHMARK_POSITIVE_BELOW_MEDIAN"
        cat2_comps.append(ScoreComponentRecord(
            category_code="SECTOR_PEER_STRENGTH", component_code="benchmark_excess_5d",
            max_points=b_ex_max, awarded_points=pts, available_points=b_ex_max, unknown_points=Decimal("0"),
            input_value={"benchmark_code": bcode, "rs_vs_nifty_5d": float(b_rs5), "percentile": float(b_pct) if b_pct is not None else None},
            threshold={"top_q": 0.75, "second_q": 0.50, "population_size": universe_percentiles.get("benchmark_rs_5d", {}).get("population_size", 0)},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=tpl, method_version=cfg.version,
        ))

    # 2B. Primary benchmark trend (4 pts)
    bt_cfg = sp_cfg["benchmark_trend"]
    bt_max = Decimal(str(bt_cfg["max_points"]))
    b_abv_r20 = bi.get("above_rising_ema20")
    b_abv_50 = bi.get("above_ema50")
    if b_abv_r20 is None and b_abv_50 is None:
        cat2_comps.append(ScoreComponentRecord(
            category_code="SECTOR_PEER_STRENGTH", component_code="benchmark_trend",
            max_points=bt_max, awarded_points=None, available_points=Decimal("0"), unknown_points=bt_max,
            input_value=None, threshold={"above_rising_ema20": True, "above_ema50": True},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="BENCHMARK_TREND_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        c1 = bool(b_abv_r20)
        c2 = bool(b_abv_50)
        pts = (
            Decimal(str(bt_cfg.get("above_rising_20ema_and_50ema_points", 4)))
            if (c1 and c2)
            else (Decimal(str(bt_cfg.get("one_condition_points", 2))) if (c1 or c2) else Decimal("0"))
        )
        cat2_comps.append(ScoreComponentRecord(
            category_code="SECTOR_PEER_STRENGTH", component_code="benchmark_trend",
            max_points=bt_max, awarded_points=pts, available_points=bt_max, unknown_points=Decimal("0"),
            input_value={"above_rising_ema20": c1, "above_ema50": c2},
            threshold={"both": 4, "one": 2},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code="BENCHMARK_TREND_STRONG" if (c1 and c2) else ("BENCHMARK_TREND_PARTIAL" if (c1 or c2) else "BENCHMARK_TREND_WEAK"),
            method_version=cfg.version,
        ))

    # 2C. Peer participation (4 pts: >60% above rising 20 EMA = 4; 50-60% = 2; <50% = 0)
    pp_cfg = sp_cfg["peer_participation"]
    pp_max = Decimal(str(pp_cfg["max_points"]))
    peers_r20 = _dec(bi.get("pct_peers_above_rising_ema20"))
    if peers_r20 is None:
        cat2_comps.append(ScoreComponentRecord(
            category_code="SECTOR_PEER_STRENGTH", component_code="peer_participation",
            max_points=pp_max, awarded_points=None, available_points=Decimal("0"), unknown_points=pp_max,
            input_value=None, threshold={"full_pct": 60, "partial_pct": 50},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="PEER_PARTICIPATION_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        pct100 = peers_r20 * Decimal("100")
        full_p = Decimal(str(pp_cfg.get("full_points_above_rising_20ema_pct", 60)))
        part_p = Decimal(str(pp_cfg.get("partial_points_above_rising_20ema_pct", 50)))
        pts = Decimal("4") if pct100 > full_p else (Decimal("2") if pct100 >= part_p else Decimal("0"))
        cat2_comps.append(ScoreComponentRecord(
            category_code="SECTOR_PEER_STRENGTH", component_code="peer_participation",
            max_points=pp_max, awarded_points=pts, available_points=pp_max, unknown_points=Decimal("0"),
            input_value={"pct_peers_above_rising_ema20": float(pct100)},
            threshold={"full_gt_pct": float(full_p), "partial_ge_pct": float(part_p)},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code="PEER_PARTICIPATION_STRONG" if pts == Decimal("4") else ("PEER_PARTICIPATION_MODERATE" if pts == Decimal("2") else "PEER_PARTICIPATION_WEAK"),
            method_version=cfg.version,
        ))

    # Apply parent-index proxy category cap (8/15) while preserving raw audit
    proxy_cap = Decimal(str(sp_cfg.get("parent_index_proxy_max_category_points", 8)))
    cat2_raw_earned = sum((c.awarded_points or Decimal("0") for c in cat2_comps), Decimal("0"))
    cat2_proxy_capped = False
    if is_proxy and cat2_raw_earned > proxy_cap:
        cat2_proxy_capped = True
        scale = proxy_cap / cat2_raw_earned
        running = Decimal("0")
        for idx_c, comp in enumerate(cat2_comps):
            if comp.awarded_points is not None:
                if idx_c == len(cat2_comps) - 1:
                    comp.awarded_points = _q4(max(Decimal("0"), proxy_cap - running))
                else:
                    comp.awarded_points = _q4(comp.awarded_points * scale)
                    running += comp.awarded_points
                comp.explanation_template_code += "_PROXY_CAPPED"
    components.extend(cat2_comps)

    # =========================================================================
    # Category 3: Individual Stock Relative Strength — 15 points (7 + 5 + 3)
    # =========================================================================
    rs_cfg = cfg.stock_relative_strength_score

    # 3A. 5D excess vs Nifty 50 (7 pts)
    rn_cfg = rs_cfg["excess_5d_vs_nifty"]
    rn_max = Decimal(str(rn_cfg["max_points"]))
    rs_n5 = _dec(f.get("rs_excess_nifty_5d"))
    rs_n5_pct = (universe_percentiles.get("rs_nifty_5d", {}).get("percentiles") or {}).get(security_key)
    if rs_n5 is None:
        components.append(ScoreComponentRecord(
            category_code="STOCK_RELATIVE_STRENGTH", component_code="excess_5d_vs_nifty",
            max_points=rn_max, awarded_points=None, available_points=Decimal("0"), unknown_points=rn_max,
            input_value=None, threshold={"top_q": 0.75, "second_q": 0.50},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="RS_NIFTY_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        if rs_n5 <= Decimal("0"):
            pts = Decimal("0")
            tpl = "RS_NIFTY_NONPOSITIVE"
        elif rs_n5_pct is not None and rs_n5_pct >= Decimal("0.75"):
            pts = Decimal("7")
            tpl = "RS_NIFTY_TOP_QUARTILE"
        elif rs_n5_pct is not None and rs_n5_pct >= Decimal("0.50"):
            pts = Decimal("5")
            tpl = "RS_NIFTY_SECOND_QUARTILE"
        else:
            pts = Decimal("3")
            tpl = "RS_NIFTY_POSITIVE_BELOW_MEDIAN"
        components.append(ScoreComponentRecord(
            category_code="STOCK_RELATIVE_STRENGTH", component_code="excess_5d_vs_nifty",
            max_points=rn_max, awarded_points=pts, available_points=rn_max, unknown_points=Decimal("0"),
            input_value={"rs_excess_nifty_5d": float(rs_n5), "percentile": float(rs_n5_pct) if rs_n5_pct is not None else None},
            threshold={"population_size": universe_percentiles.get("rs_nifty_5d", {}).get("population_size", 0), "method": "average_rank_pct"},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=tpl, method_version=cfg.version,
        ))

    # 3B. 5D excess vs Primary Benchmark (5 pts)
    rb_cfg = rs_cfg["excess_5d_vs_primary_benchmark"]
    rb_max = Decimal(str(rb_cfg["max_points"]))
    rs_b5 = _dec(f.get("rs_excess_benchmark_5d"))
    rs_b5_pct = (universe_percentiles.get("rs_bench_5d", {}).get("percentiles") or {}).get(security_key)
    if rs_b5 is None:
        components.append(ScoreComponentRecord(
            category_code="STOCK_RELATIVE_STRENGTH", component_code="excess_5d_vs_primary_benchmark",
            max_points=rb_max, awarded_points=None, available_points=Decimal("0"), unknown_points=rb_max,
            input_value=None, threshold={"top_half": 0.50},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="RS_BENCHMARK_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        if rs_b5 <= Decimal("0"):
            pts = Decimal("0")
            tpl = "RS_BENCHMARK_NONPOSITIVE"
        elif rs_b5_pct is not None and rs_b5_pct >= Decimal("0.50"):
            pts = Decimal("5")
            tpl = "RS_BENCHMARK_TOP_HALF"
        else:
            pts = Decimal("3")
            tpl = "RS_BENCHMARK_POSITIVE_LOWER_HALF"
        components.append(ScoreComponentRecord(
            category_code="STOCK_RELATIVE_STRENGTH", component_code="excess_5d_vs_primary_benchmark",
            max_points=rb_max, awarded_points=pts, available_points=rb_max, unknown_points=Decimal("0"),
            input_value={"rs_excess_benchmark_5d": float(rs_b5), "percentile": float(rs_b5_pct) if rs_b5_pct is not None else None},
            threshold={"population_size": universe_percentiles.get("rs_bench_5d", {}).get("population_size", 0)},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=tpl, method_version=cfg.version,
        ))

    # 3C. 3D / 10D momentum consistency vs Nifty 50 (3 pts)
    mc_cfg = rs_cfg["momentum_consistency_3d_10d"]
    mc_max = Decimal(str(mc_cfg["max_points"]))
    rs_n3 = _dec(f.get("rs_excess_nifty_3d"))
    rs_n10 = _dec(f.get("rs_excess_nifty_10d"))
    if rs_n3 is None or rs_n10 is None:
        components.append(ScoreComponentRecord(
            category_code="STOCK_RELATIVE_STRENGTH", component_code="momentum_consistency_3d_10d",
            max_points=mc_max, awarded_points=None, available_points=Decimal("0"), unknown_points=mc_max,
            input_value={"rs_3d": float(rs_n3) if rs_n3 is not None else None, "rs_10d": float(rs_n10) if rs_n10 is not None else None},
            threshold={"both_positive": 3, "one_positive": 1},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="MOMENTUM_CONSISTENCY_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        p3 = rs_n3 > Decimal("0")
        p10 = rs_n10 > Decimal("0")
        pts = Decimal("3") if (p3 and p10) else (Decimal("1") if (p3 or p10) else Decimal("0"))
        components.append(ScoreComponentRecord(
            category_code="STOCK_RELATIVE_STRENGTH", component_code="momentum_consistency_3d_10d",
            max_points=mc_max, awarded_points=pts, available_points=mc_max, unknown_points=Decimal("0"),
            input_value={"rs_3d": float(rs_n3), "rs_10d": float(rs_n10)},
            threshold={"both_positive": 3, "one_positive": 1},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code="MOMENTUM_CONSISTENT_BOTH" if (p3 and p10) else ("MOMENTUM_CONSISTENT_ONE" if (p3 or p10) else "MOMENTUM_CONSISTENT_NONE"),
            method_version=cfg.version,
        ))

    # =========================================================================
    # Category 4: Trend and Breakout Setup — 25 points (10 + 5 + 4 + 3 + 3)
    # =========================================================================
    tb_cfg = cfg.trend_breakout_score
    bk_state = str(f.get("breakout_state") or BreakoutState.DATA_INCOMPLETE.value)
    bk_type = f.get("breakout_type")
    close_loc = _dec(f.get("close_location"))

    # 4A. Breakout quality (10 pts)
    bq_max = Decimal(str(tb_cfg["breakout_quality"]["max_points"]))
    if bk_state == BreakoutState.DATA_INCOMPLETE.value:
        components.append(ScoreComponentRecord(
            category_code="TREND_BREAKOUT_SETUP", component_code="breakout_quality",
            max_points=bq_max, awarded_points=None, available_points=Decimal("0"), unknown_points=bq_max,
            input_value=bk_state, threshold={"50d_52w": 10, "20d_range": 8},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="BREAKOUT_DATA_INCOMPLETE", method_version=cfg.version,
        ))
    else:
        if bk_state == BreakoutState.CONFIRMED_DAILY_BREAKOUT.value:
            pts = Decimal("10") if bk_type in {BreakoutType.HIGH_50D.value, BreakoutType.HIGH_52W.value} else (Decimal("8") if bk_type in {BreakoutType.HIGH_20D.value, BreakoutType.RANGE_5_20D.value} else Decimal("0"))
            tpl = f"CONFIRMED_{bk_type}"
        else:
            pts = Decimal("0")  # Pre-breakout = 0 in trade score (Section 9)!
            tpl = f"NO_CONFIRMED_BREAKOUT_{bk_state}"
        components.append(ScoreComponentRecord(
            category_code="TREND_BREAKOUT_SETUP", component_code="breakout_quality",
            max_points=bq_max, awarded_points=pts, available_points=bq_max, unknown_points=Decimal("0"),
            input_value={"breakout_state": bk_state, "breakout_type": bk_type},
            threshold={"50d_52w": 10, "20d_range": 8, "pre_breakout": 0},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=tpl, method_version=cfg.version,
        ))

    # 4B. Close acceptance beyond breakout level (5 pts: confirmed + loc>=0.70=5, loc>=0.50=3, marginal=1, below=0)
    ca_cfg = tb_cfg["close_acceptance"]
    ca_max = Decimal(str(ca_cfg["max_points"]))
    if bk_state == BreakoutState.DATA_INCOMPLETE.value:
        components.append(ScoreComponentRecord(
            category_code="TREND_BREAKOUT_SETUP", component_code="close_acceptance",
            max_points=ca_max, awarded_points=None, available_points=Decimal("0"), unknown_points=ca_max,
            input_value=None, threshold={"full_loc_min": 0.70, "part_loc_min": 0.50},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="CLOSE_ACCEPTANCE_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        confirmed_close = bk_state in {
            BreakoutState.CONFIRMED_DAILY_BREAKOUT.value,
            BreakoutState.CLOSE_ABOVE_LEVEL_UNCONFIRMED_VOLUME.value,
        }
        if confirmed_close and close_loc is not None and close_loc >= Decimal("0.70"):
            pts = Decimal("5")
            tpl = "CLOSE_ACCEPTANCE_STRONG"
        elif confirmed_close and close_loc is not None and close_loc >= Decimal("0.50"):
            pts = Decimal("3")
            tpl = "CLOSE_ACCEPTANCE_MODERATE"
        elif confirmed_close or bk_state == BreakoutState.INTRADAY_PENETRATION_ONLY.value:
            pts = Decimal("1")
            tpl = "CLOSE_ACCEPTANCE_MARGINAL"
        else:
            pts = Decimal("0")
            tpl = "CLOSE_BELOW_BREAKOUT_LEVEL"
        components.append(ScoreComponentRecord(
            category_code="TREND_BREAKOUT_SETUP", component_code="close_acceptance",
            max_points=ca_max, awarded_points=pts, available_points=ca_max, unknown_points=Decimal("0"),
            input_value={"breakout_state": bk_state, "close_location": float(close_loc) if close_loc is not None else None},
            threshold={"full_loc_min": 0.70, "partial_loc_min": 0.50},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=tpl, method_version=cfg.version,
        ))

    # 4C. 20 EMA trend (4 pts)
    e20_max = Decimal(str(tb_cfg["ema20"]["max_points"]))
    c_abv20 = f.get("close_above_ema20")
    e20_up = f.get("ema20_rising_5d")
    e20_s5 = _dec(f.get("ema20_slope_5"))
    if c_abv20 is None or e20_up is None:
        components.append(ScoreComponentRecord(
            category_code="TREND_BREAKOUT_SETUP", component_code="ema20",
            max_points=e20_max, awarded_points=None, available_points=Decimal("0"), unknown_points=e20_max,
            input_value=None, threshold={"above_rising": 4, "above_flat": 2},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="EMA20_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        is_flat = e20_s5 is not None and abs(e20_s5) <= Decimal("0.001")
        pts = Decimal("4") if (c_abv20 and e20_up) else (Decimal("2") if (c_abv20 and is_flat) else Decimal("0"))
        components.append(ScoreComponentRecord(
            category_code="TREND_BREAKOUT_SETUP", component_code="ema20",
            max_points=e20_max, awarded_points=pts, available_points=e20_max, unknown_points=Decimal("0"),
            input_value={"close_above_ema20": c_abv20, "ema20_rising_5d": e20_up, "ema20_slope_5": float(e20_s5) if e20_s5 is not None else None},
            threshold={"above_rising": 4, "above_flat": 2},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code="EMA20_ABOVE_RISING" if pts == Decimal("4") else ("EMA20_ABOVE_FLAT" if pts == Decimal("2") else "EMA20_BELOW_OR_FALLING"),
            method_version=cfg.version,
        ))

    # 4D. 50 EMA trend (3 pts)
    e50_max = Decimal(str(tb_cfg["ema50"]["max_points"]))
    c_abv50 = f.get("close_above_ema50")
    e50_s5 = _dec(f.get("ema50_slope_5"))
    if c_abv50 is None or e50_s5 is None:
        components.append(ScoreComponentRecord(
            category_code="TREND_BREAKOUT_SETUP", component_code="ema50",
            max_points=e50_max, awarded_points=None, available_points=Decimal("0"), unknown_points=e50_max,
            input_value=None, threshold={"above_rising": 3, "above_flat": 1},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="EMA50_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        e50_up = e50_s5 > Decimal("0")
        e50_flat = abs(e50_s5) <= Decimal("0.001")
        pts = Decimal("3") if (c_abv50 and e50_up) else (Decimal("1") if (c_abv50 and e50_flat) else Decimal("0"))
        components.append(ScoreComponentRecord(
            category_code="TREND_BREAKOUT_SETUP", component_code="ema50",
            max_points=e50_max, awarded_points=pts, available_points=e50_max, unknown_points=Decimal("0"),
            input_value={"close_above_ema50": c_abv50, "ema50_slope_5": float(e50_s5)},
            threshold={"above_rising": 3, "above_flat": 1},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code="EMA50_ABOVE_RISING" if pts == Decimal("3") else ("EMA50_ABOVE_FLAT" if pts == Decimal("1") else "EMA50_BELOW_OR_FALLING"),
            method_version=cfg.version,
        ))

    # 4E. Higher-High / Higher-Low Structure (3 pts)
    hh_max = Decimal(str(tb_cfg["higher_high_higher_low"]["max_points"]))
    ps_st = str(f.get("price_structure_state") or PriceStructureState.INSUFFICIENT_HISTORY.value)
    if ps_st == PriceStructureState.INSUFFICIENT_HISTORY.value:
        components.append(ScoreComponentRecord(
            category_code="TREND_BREAKOUT_SETUP", component_code="higher_high_higher_low",
            max_points=hh_max, awarded_points=None, available_points=Decimal("0"), unknown_points=hh_max,
            input_value=ps_st, threshold={"both": 3, "one": 1},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="PRICE_STRUCTURE_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        hh = bool(f.get("higher_high"))
        hl = bool(f.get("higher_low"))
        pts = Decimal("3") if (hh and hl) else (Decimal("1") if (hh or hl) else Decimal("0"))
        components.append(ScoreComponentRecord(
            category_code="TREND_BREAKOUT_SETUP", component_code="higher_high_higher_low",
            max_points=hh_max, awarded_points=pts, available_points=hh_max, unknown_points=Decimal("0"),
            input_value={"state": ps_st, "higher_high": hh, "higher_low": hl},
            threshold={"both": 3, "one": 1},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=ps_st, method_version=cfg.version,
        ))

    # =========================================================================
    # Category 5: Volume and Delivery — 15 points (8 + 5 + 2)
    # Missing delivery = UNKNOWN (never redistributed!); genuine N/A redistributes inside Cat 5 ONLY!
    # =========================================================================
    vd_cfg = cfg.volume_delivery_score
    cat5_comps: list[ScoreComponentRecord] = []

    # 5A. Breakout relative volume (8 pts)
    rv_cfg = vd_cfg["breakout_relative_volume"]
    rv_max = Decimal(str(rv_cfg["max_points"]))
    vol_r = _dec(f.get("volume_ratio_20d_mean"))
    if vol_r is None:
        cat5_comps.append(ScoreComponentRecord(
            category_code="VOLUME_DELIVERY", component_code="breakout_relative_volume",
            max_points=rv_max, awarded_points=None, available_points=Decimal("0"), unknown_points=rv_max,
            input_value=None, threshold={"full": 2.0, "strong": 1.5, "moderate": 1.2},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="VOLUME_RATIO_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        if vol_r >= Decimal("2.0"):
            pts, tpl = Decimal("8"), "RVOL_VERY_HIGH"
        elif vol_r >= Decimal("1.5"):
            pts, tpl = Decimal("6"), "RVOL_HIGH"
        elif vol_r >= Decimal("1.2"):
            pts, tpl = Decimal("3"), "RVOL_MODERATE"
        else:
            pts, tpl = Decimal("0"), "RVOL_BELOW_1_2X"
        cat5_comps.append(ScoreComponentRecord(
            category_code="VOLUME_DELIVERY", component_code="breakout_relative_volume",
            max_points=rv_max, awarded_points=pts, available_points=rv_max, unknown_points=Decimal("0"),
            input_value=float(vol_r), threshold={"full": 2.0, "strong": 1.5, "moderate": 1.2},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=tpl, method_version=cfg.version,
        ))

    # 5B. Delivery vs own prior-20-session median (5 pts)
    dv_cfg = vd_cfg["delivery_vs_prior_median"]
    dv_max = Decimal(str(dv_cfg["max_points"]))
    deliv_r = _dec(f.get("delivery_ratio_20d"))
    ret_1d = _dec(f.get("return_1d"))
    price_pos = ret_1d is not None and ret_1d > Decimal("0")

    if not delivery_applicable:
        cat5_comps.append(ScoreComponentRecord(
            category_code="VOLUME_DELIVERY", component_code="delivery_vs_prior_median",
            max_points=dv_max, awarded_points=None, available_points=Decimal("0"), unknown_points=Decimal("0"),
            input_value="NOT_APPLICABLE", threshold={"full_ratio": 1.2, "base_ratio": 1.0},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.NOT_APPLICABLE.value,
            explanation_template_code="DELIVERY_NOT_APPLICABLE_REDISTRIBUTED", method_version=cfg.version,
        ))
    elif deliv_r is None:
        # Missing delivery is UNKNOWN, NEVER 0 and NEVER redistributed!
        cat5_comps.append(ScoreComponentRecord(
            category_code="VOLUME_DELIVERY", component_code="delivery_vs_prior_median",
            max_points=dv_max, awarded_points=None, available_points=Decimal("0"), unknown_points=dv_max,
            input_value=f.get("delivery_state"), threshold={"full_ratio": 1.2, "base_ratio": 1.0},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="DELIVERY_DATA_MISSING_OR_UNKNOWN", method_version=cfg.version,
        ))
    else:
        if deliv_r >= Decimal("1.20") and price_pos:
            pts, tpl = Decimal("5"), "DELIVERY_STRONG_WITH_POSITIVE_PRICE"
        elif deliv_r >= Decimal("1.00") and price_pos:
            pts, tpl = Decimal("3"), "DELIVERY_ABOVE_BASELINE_POSITIVE_PRICE"
        else:
            pts, tpl = Decimal("0"), "DELIVERY_BELOW_BASELINE_OR_NONPOSITIVE_PRICE"
        cat5_comps.append(ScoreComponentRecord(
            category_code="VOLUME_DELIVERY", component_code="delivery_vs_prior_median",
            max_points=dv_max, awarded_points=pts, available_points=dv_max, unknown_points=Decimal("0"),
            input_value={"delivery_ratio_20d": float(deliv_r), "return_1d": float(ret_1d) if ret_1d is not None else None},
            threshold={"full_ratio": 1.20, "base_ratio": 1.00, "positive_price_required": True},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=tpl, method_version=cfg.version,
        ))

    # 5C. OBV trend confirmation (2 pts)
    obv_max = Decimal(str(vd_cfg["obv"]["max_points"]))
    obv_dir = f.get("obv_direction_5d")
    if obv_dir not in {"RISING", "FLAT", "FALLING"}:
        cat5_comps.append(ScoreComponentRecord(
            category_code="VOLUME_DELIVERY", component_code="obv",
            max_points=obv_max, awarded_points=None, available_points=Decimal("0"), unknown_points=obv_max,
            input_value=obv_dir, threshold={"rising": 2, "flat": 1, "falling": 0},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="OBV_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        pts = Decimal("2") if obv_dir == "RISING" else (Decimal("1") if obv_dir == "FLAT" else Decimal("0"))
        cat5_comps.append(ScoreComponentRecord(
            category_code="VOLUME_DELIVERY", component_code="obv",
            max_points=obv_max, awarded_points=pts, available_points=obv_max, unknown_points=Decimal("0"),
            input_value=obv_dir, threshold={"rising": 2, "flat": 1, "falling": 0},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=f"OBV_{obv_dir}", method_version=cfg.version,
        ))

    # Same-category N/A redistribution ONLY when delivery_applicable is False (never when UNKNOWN!)
    if not delivery_applicable:
        na_pool = dv_max
        non_na = [c for c in cat5_comps if c.component_status != ComponentStatus.NOT_APPLICABLE.value]
        denom = sum((c.max_points for c in non_na), Decimal("0"))
        if denom > 0:
            factor = (denom + na_pool) / denom
            for c in non_na:
                c.max_points = _q4(c.max_points * factor)
                if c.component_status == ComponentStatus.AVAILABLE.value and c.awarded_points is not None:
                    c.awarded_points = _q4(c.awarded_points * factor)
                    c.available_points = c.max_points
                else:
                    c.unknown_points = c.max_points
    components.extend(cat5_comps)

    # =========================================================================
    # Category 6: Liquidity & Risk-Screening Proxy — 10 points (4 + 2 + 2 + 2; ZERO ATR!)
    # =========================================================================
    lr_cfg = cfg.liquidity_risk_score

    # 6A. 20D median traded value (4 pts)
    tv_max = Decimal(str(lr_cfg["median_traded_value_20d"]["max_points"]))
    med_tv = _dec(f.get("median_traded_value_20d_inr"))
    if med_tv is None:
        components.append(ScoreComponentRecord(
            category_code="LIQUIDITY_RISK", component_code="median_traded_value_20d",
            max_points=tv_max, awarded_points=None, available_points=Decimal("0"), unknown_points=tv_max,
            input_value=None, threshold={"20cr": 4, "10cr": 3, "5cr": 2},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="TURNOVER_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        if med_tv >= Decimal("200000000"):
            pts, tpl = Decimal("4"), "TURNOVER_GE_20CR"
        elif med_tv >= Decimal("100000000"):
            pts, tpl = Decimal("3"), "TURNOVER_10_TO_20CR"
        elif med_tv >= Decimal("50000000"):
            pts, tpl = Decimal("2"), "TURNOVER_5_TO_10CR"
        else:
            pts, tpl = Decimal("0"), "TURNOVER_BELOW_5CR"
        components.append(ScoreComponentRecord(
            category_code="LIQUIDITY_RISK", component_code="median_traded_value_20d",
            max_points=tv_max, awarded_points=pts, available_points=tv_max, unknown_points=Decimal("0"),
            input_value=float(med_tv), threshold={"20cr": 4, "10cr": 3, "5cr": 2},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=tpl, method_version=cfg.version,
        ))

    # 6B. Spread / execution quality (2 pts; unavailable/stale = UNKNOWN!)
    sp_max = Decimal(str(lr_cfg["spread"]["max_points"]))
    if spread_status == "AVAILABLE" and spread_pct is not None:
        if spread_pct <= Decimal("0.10"):
            pts, tpl = Decimal("2"), "SPREAD_TIGHT_LE_0_10"
        elif spread_pct <= Decimal("0.20"):
            pts, tpl = Decimal("1"), "SPREAD_ACCEPTABLE_LE_0_20"
        else:
            pts, tpl = Decimal("0"), "SPREAD_ABOVE_MAX"
        components.append(ScoreComponentRecord(
            category_code="LIQUIDITY_RISK", component_code="spread",
            max_points=sp_max, awarded_points=pts, available_points=sp_max, unknown_points=Decimal("0"),
            input_value=float(spread_pct), threshold={"full_max_pct": 0.10, "partial_max_pct": 0.20},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=tpl, method_version=cfg.version,
        ))
    else:
        components.append(ScoreComponentRecord(
            category_code="LIQUIDITY_RISK", component_code="spread",
            max_points=sp_max, awarded_points=None, available_points=Decimal("0"), unknown_points=sp_max,
            input_value=spread_status, threshold={"full_max_pct": 0.10, "partial_max_pct": 0.20},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code=f"SPREAD_{spread_status}", method_version=cfg.version,
        ))

    # 6C. Preliminary structural stop distance feasibility (2 pts; 0.35%-2.50%, NO ATR!)
    sd_max = Decimal(str(lr_cfg["preliminary_structural_stop_distance"]["max_points"]))
    sd_val = _dec(preliminary_risk.get("stop_distance_pct"))
    if sd_val is None:
        components.append(ScoreComponentRecord(
            category_code="LIQUIDITY_RISK", component_code="preliminary_structural_stop_distance",
            max_points=sd_max, awarded_points=None, available_points=Decimal("0"), unknown_points=sd_max,
            input_value=None, threshold={"min_pct": 0.35, "max_pct": 2.50},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="PRELIM_STOP_UNAVAILABLE", method_version=cfg.version,
        ))
    else:
        if Decimal("0.50") <= sd_val <= Decimal("2.20"):
            pts, tpl = Decimal("2"), "PRELIM_STOP_COMFORTABLE"
        elif Decimal("0.35") <= sd_val <= Decimal("2.50"):
            pts, tpl = Decimal("1"), "PRELIM_STOP_BORDERLINE"
        else:
            pts, tpl = Decimal("0"), "PRELIM_STOP_OUTSIDE_LIMITS"
            extra_reasons.append(make_reason(
                "RISK_PRELIMINARY_STOP_DISTANCE_OUTSIDE_LIMIT",
                message=f"Preliminary structural invalidation distance is {float(sd_val):.2f}%, outside the configured 0.35%–2.50% screening range.",
                observed_value=float(sd_val),
                observed_unit="percent",
                threshold_operator="between",
                threshold_value=[0.35, 2.50],
                source_feature="preliminary_stop_distance_pct",
                source_snapshot_id=snap_id,
                as_of_session=scan_session_iso,
                blocking=True,
                method_version=cfg.version,
                reconsider_when="Reconsider when price structure offers a valid invalidation level within 0.35%–2.50%.",
            ))
        components.append(ScoreComponentRecord(
            category_code="LIQUIDITY_RISK", component_code="preliminary_structural_stop_distance",
            max_points=sd_max, awarded_points=pts, available_points=sd_max, unknown_points=Decimal("0"),
            input_value=float(sd_val), threshold={"min_pct": 0.35, "max_pct": 2.50},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=tpl, method_version=cfg.version,
        ))

    # 6D. Preliminary reward-to-risk to next overhead reference (2 pts; >=2.0R=2, >=1.5R=1, <1.5R blocks!)
    rr_max = Decimal(str(lr_cfg["preliminary_reward_risk"]["max_points"]))
    pr_val = _dec(preliminary_risk.get("preliminary_r"))
    if pr_val is None:
        components.append(ScoreComponentRecord(
            category_code="LIQUIDITY_RISK", component_code="preliminary_reward_risk",
            max_points=rr_max, awarded_points=None, available_points=Decimal("0"), unknown_points=rr_max,
            input_value=None, threshold={"full_min_r": 2.0, "min_candidate_r": 1.5},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
            explanation_template_code="OVERHEAD_REFERENCE_UNAVAILABLE", method_version=cfg.version,
        ))
        extra_reasons.append(make_reason(
            "RISK_OVERHEAD_REFERENCE_UNAVAILABLE",
            message="No overhead reference level strictly above current close; preliminary reward-to-risk cannot be verified.",
            observed_value=None,
            observed_unit="R_multiple",
            threshold_operator=">=",
            threshold_value=1.5,
            source_feature="next_overhead_reference",
            source_snapshot_id=snap_id,
            as_of_session=scan_session_iso,
            blocking=False,
            severity=ReasonSeverity.WARN.value,
            method_version=cfg.version,
        ))
    else:
        if pr_val >= Decimal("2.0"):
            pts, tpl = Decimal("2"), "PRELIM_R_GE_2_0"
        elif pr_val >= Decimal("1.5"):
            pts, tpl = Decimal("1"), "PRELIM_R_1_5_TO_2_0"
        else:
            pts, tpl = Decimal("0"), "PRELIM_R_BELOW_1_5"
            extra_reasons.append(make_reason(
                "RISK_PRELIMINARY_REWARD_RISK_BELOW_MIN",
                message=f"Preliminary upside room to next overhead reference yields {float(pr_val):.2f}R, below the 1.50R minimum.",
                observed_value=float(pr_val),
                observed_unit="R_multiple",
                threshold_operator=">=",
                threshold_value=1.5,
                source_feature="preliminary_reward_risk",
                source_snapshot_id=snap_id,
                as_of_session=scan_session_iso,
                blocking=True,
                method_version=cfg.version,
                reconsider_when="Reconsider when overhead resistance leaves at least 1.5R preliminary upside room.",
            ))
        components.append(ScoreComponentRecord(
            category_code="LIQUIDITY_RISK", component_code="preliminary_reward_risk",
            max_points=rr_max, awarded_points=pts, available_points=rr_max, unknown_points=Decimal("0"),
            input_value=float(pr_val), threshold={"full_min_r": 2.0, "min_candidate_r": 1.5},
            feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
            explanation_template_code=tpl, method_version=cfg.version,
        ))

    # =========================================================================
    # Category 7: Catalyst & Positioning — 10 points (PHASE 4 OWNER!)
    # Before Phase 4: ALL 4 components are PENDING_PHASE_4 (available=0, unknown=10)!
    # =========================================================================
    cp_cfg = cfg.catalyst_positioning_score["components"]
    phase4_resolved = False
    na_pool_7 = Decimal("0")

    if phase4_inputs is None:
        for comp_key, meta in cp_cfg.items():
            mx = Decimal(str(meta["max_points"]))
            components.append(ScoreComponentRecord(
                category_code="CATALYST_POSITIONING",
                component_code=comp_key,
                max_points=mx,
                awarded_points=None,
                available_points=Decimal("0"),
                unknown_points=mx,
                input_value="PENDING_PHASE_4",
                threshold={"max_points": int(mx), "owner_phase": 4},
                feature_snapshot_id=snap_id,
                component_status=ComponentStatus.PENDING_PHASE_4.value,
                explanation_template_code="PENDING_PHASE_4_INVESTIGATION",
                method_version=cfg.version,
            ))
        extra_reasons.append(make_reason(
            "SCORE_INPUTS_PENDING_PHASE4",
            message="Catalyst, event-calendar, F&O positioning, and bulk/block deal points (10/100) await Phase 4 clearance. Score is provisional out of 90 (never scaled to 100).",
            observed_value="PENDING_PHASE_4",
            observed_unit="points",
            threshold_operator="==",
            threshold_value=10,
            source_feature="catalyst_positioning_score",
            source_snapshot_id=snap_id,
            as_of_session=scan_session_iso,
            blocking=False,
            severity=ReasonSeverity.INFO.value,
            method_version=cfg.version,
        ))
    else:
        # Phase 4 integration contract: recompute deterministically from supplied Phase 4 subcomponents
        cat7_comps: list[ScoreComponentRecord] = []
        na_pool_7 = Decimal("0")
        for comp_key, meta in cp_cfg.items():
            mx = Decimal(str(meta["max_points"]))
            p4_item = phase4_inputs.get(comp_key) or {}
            st = str(p4_item.get("status") or ComponentStatus.UNKNOWN.value)
            if st == ComponentStatus.NOT_APPLICABLE.value:
                na_pool_7 += mx
                cat7_comps.append(ScoreComponentRecord(
                    category_code="CATALYST_POSITIONING", component_code=comp_key,
                    max_points=mx, awarded_points=None, available_points=Decimal("0"), unknown_points=Decimal("0"),
                    input_value="NOT_APPLICABLE", threshold={"max_points": int(mx)},
                    feature_snapshot_id=snap_id, component_status=ComponentStatus.NOT_APPLICABLE.value,
                    explanation_template_code=f"{comp_key.upper()}_NA_REDISTRIBUTED", method_version=cfg.version,
                ))
            elif st in {ComponentStatus.AVAILABLE.value, "AVAILABLE_NEUTRAL"} and p4_item.get("points") is not None:
                pts = min(mx, max(Decimal("0"), Decimal(str(p4_item["points"]))))
                cat7_comps.append(ScoreComponentRecord(
                    category_code="CATALYST_POSITIONING", component_code=comp_key,
                    max_points=mx, awarded_points=pts, available_points=mx, unknown_points=Decimal("0"),
                    input_value=p4_item.get("evidence"), threshold={"max_points": int(mx)},
                    feature_snapshot_id=snap_id, component_status=ComponentStatus.AVAILABLE.value,
                    explanation_template_code=str(p4_item.get("template") or "PHASE_4_RESOLVED"), method_version=cfg.version,
                ))
            else:
                cat7_comps.append(ScoreComponentRecord(
                    category_code="CATALYST_POSITIONING", component_code=comp_key,
                    max_points=mx, awarded_points=None, available_points=Decimal("0"), unknown_points=mx,
                    input_value=st, threshold={"max_points": int(mx)},
                    feature_snapshot_id=snap_id, component_status=ComponentStatus.UNKNOWN.value,
                    explanation_template_code=f"{comp_key.upper()}_UNKNOWN", method_version=cfg.version,
                ))

        if na_pool_7 > 0:
            non_na_7 = [c for c in cat7_comps if c.component_status != ComponentStatus.NOT_APPLICABLE.value]
            denom_7 = sum((c.max_points for c in non_na_7), Decimal("0"))
            if denom_7 > 0:
                fac = (denom_7 + na_pool_7) / denom_7
                for c in non_na_7:
                    c.max_points = _q4(c.max_points * fac)
                    if c.component_status == ComponentStatus.AVAILABLE.value and c.awarded_points is not None:
                        c.awarded_points = _q4(c.awarded_points * fac)
                        c.available_points = c.max_points
                    else:
                        c.unknown_points = c.max_points
        phase4_resolved = all(c.unknown_points == Decimal("0") for c in cat7_comps)
        components.extend(cat7_comps)

    # =========================================================================
    # Aggregate Totals (Exact Decimal Arithmetic — NEVER scale 90 to 100!)
    # =========================================================================
    earned_total = _q4(sum((c.awarded_points or Decimal("0") for c in components), Decimal("0")))
    available_total = _q4(sum((c.available_points for c in components), Decimal("0")))
    unknown_total = _q4(sum((c.unknown_points for c in components), Decimal("0")))
    coverage_pct = _q4((available_total / Decimal("100")) * Decimal("100"))

    # Provisional technical points (excluding Category 7)
    p3_comps = [c for c in components if c.category_code != "CATALYST_POSITIONING"]
    prov_earned = _q4(sum((c.awarded_points or Decimal("0") for c in p3_comps), Decimal("0")))
    prov_available = _q4(sum((c.available_points for c in p3_comps), Decimal("0")))

    final_score_100: Decimal | None = None
    score_band: str | None = None

    if phase4_resolved and available_total == Decimal("100") and unknown_total == Decimal("0"):
        final_score_100 = earned_total
        score_status = ScoreStatus.FINAL_PHASE_4_CLEARED.value
        bands = cfg.final_score_bands
        if final_score_100 >= Decimal(str(bands.get("strong_candidate_min", 85))):
            score_band = ScoreBand.STRONG_CANDIDATE.value
        elif final_score_100 >= Decimal(str(bands.get("good_candidate_min", 75))):
            score_band = ScoreBand.GOOD_CANDIDATE.value
        elif final_score_100 >= Decimal(str(bands.get("watchlist_min", 60))):
            score_band = ScoreBand.WATCHLIST_SCORE.value
        else:
            score_band = ScoreBand.LOW_PRIORITY.value
    elif feature_snap is None or available_total == Decimal("0"):
        score_status = ScoreStatus.INVALID.value if feature_snap is None else ScoreStatus.INCOMPLETE.value
    elif not phase4_resolved:
        score_status = ScoreStatus.PROVISIONAL_PHASE_3.value
    else:
        score_status = ScoreStatus.INCOMPLETE.value

    # Category summary breakdown
    cat_summary: dict[str, dict[str, Any]] = {}
    for c in components:
        entry = cat_summary.setdefault(c.category_code, {
            "earned": Decimal("0"),
            "available": Decimal("0"),
            "unknown": Decimal("0"),
            "max": Decimal("0"),
            "components": [],
        })
        entry["earned"] += (c.awarded_points or Decimal("0"))
        entry["available"] += c.available_points
        entry["unknown"] += c.unknown_points
        entry["max"] += c.max_points
        entry["components"].append(c.to_dict())

    cat_summary_json = {
        k: {
            "earned": float(_q4(v["earned"])),
            "available": float(_q4(v["available"])),
            "unknown": float(_q4(v["unknown"])),
            "max": float(_q4(v["max"])),
            "proxy_capped": (k == "SECTOR_PEER_STRENGTH" and cat2_proxy_capped),
            "components": v["components"],
        }
        for k, v in cat_summary.items()
    }

    # Available profile signature for comparable cohort ranking (Section 13.4)
    profile_parts = sorted(
        f"{c.category_code}.{c.component_code}:{c.component_status}"
        for c in p3_comps
    )
    available_profile_key = f"P3_AVAIL_{int(prov_available)}|" + (
        "FULL_90" if prov_available == Decimal("90") else f"SUBSET_{int(prov_available)}"
    )
    if phase4_resolved and available_total == Decimal("100"):
        available_profile_key = (
            "FINAL_100_FNO_NA_REDISTRIBUTED_V1" if na_pool_7 > Decimal("0") else "FINAL_100_CLEARED"
        )

    return {
        "fixed_weight_points_earned": earned_total,
        "fixed_weight_points_available": available_total,
        "unknown_points": unknown_total,
        "score_coverage_pct": coverage_pct,
        "provisional_score_points": prov_earned,
        "provisional_score_available_points": prov_available,
        "final_score_out_of_100": final_score_100,
        "score_status": score_status,
        "score_band": score_band,
        "available_profile_key": available_profile_key,
        "category_breakdown": cat_summary_json,
        "components": components,
        "extra_reasons": extra_reasons,
        "phase4_resolved": phase4_resolved,
    }
