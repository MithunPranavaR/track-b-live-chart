"""Phase 3 Mandatory Bullish Setup Filters (SETUP-001 through SETUP-012) — Section 5.

Guarantees:
- Evaluates EVERY single filter individually; NEVER stops gathering evidence after first failure.
- Consumes Phase 2 persisted feature snapshot values ONLY (never recalculates Phase 2 math).
- Missing delivery is `UNKNOWN` (`SETUP_DELIVERY_CONFIRMATION_MISSING`) and CANNOT pass `SETUP-007`.
- Parent-index proxy CANNOT pass `SETUP-003` or `SETUP-011` (explicitly flagged `SECTOR_PROXY_USED`).
- Active failed breakout fails `SETUP-010` (invalidation/rejection only, NEVER short/reversal!).
- Market `RISK_OFF` or `WEAK_MARKET` fails `SETUP-012` (suppresses new candidate promotion).
- Records `EXTENDED_FROM_BREAKOUT_REFERENCE` warning when EOD close > +2.0% above breakout ref.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from app.market_features.contracts import (
    BenchmarkType,
    BreakoutState,
    DeliveryState,
    MarketRegime,
    PriceStructureState,
)
from app.screening.config import Phase3Config
from app.screening.contracts import FilterStatus, ReasonRecord, ReasonSeverity, make_reason


def _d(v: Any) -> Decimal | None:
    if v is None:
        return None
    return Decimal(str(v))


def evaluate_setup_filters(
    *,
    feature_snap: dict[str, Any] | None,
    market_regime_snap: dict[str, Any] | None,
    benchmark_info: dict[str, Any] | None,
    scan_session: date,
    cfg: Phase3Config,
) -> dict[str, Any]:
    """Evaluate SETUP-001 through SETUP-012 independently using Phase 2 feature snapshots."""
    sf = cfg.setup_filters
    ms = cfg.market_score
    as_of = scan_session.isoformat()
    snap_id = feature_snap.get("snapshot_id") if feature_snap else None
    filters: dict[str, dict[str, Any]] = {}
    reasons: list[ReasonRecord] = []

    def _rec(fid: str, status: str, observed: Any, threshold: Any, unit: str, msg: str) -> None:
        filters[fid] = {
            "filter_id": fid,
            "status": status,
            "observed_value": observed,
            "threshold": threshold,
            "unit": unit,
            "as_of_session": as_of,
            "message": msg,
        }

    f = feature_snap or {}

    # --- SETUP-001: 5-day return > 0% ---
    r5 = _d(f.get("return_5d"))
    if r5 is None:
        _rec("SETUP-001", FilterStatus.UNKNOWN.value, None, "> 0%", "ratio", "5-session return unavailable.")
    elif r5 > Decimal("0"):
        _rec("SETUP-001", FilterStatus.PASS.value, float(r5), "> 0%", "ratio", f"5-session return is +{float(r5)*100:.2f}%.")
    else:
        _rec("SETUP-001", FilterStatus.FAIL.value, float(r5), "> 0%", "ratio", f"5-session return is {float(r5)*100:.2f}% (must be > 0%).")
        reasons.append(make_reason(
            "SETUP_5D_RETURN_NONPOSITIVE",
            message=f"Stock 5-session return is {float(r5)*100:.2f}%, which is not strictly positive.",
            observed_value=round(float(r5) * 100.0, 4),
            observed_unit="percent",
            threshold_operator=">",
            threshold_value=0,
            source_feature="return_5d",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider when 5-session return turns strictly positive.",
        ))

    # --- SETUP-002: 5D excess return vs Nifty 50 > 0 percentage points ---
    rs_n5 = _d(f.get("rs_excess_nifty_5d"))
    if rs_n5 is None:
        _rec("SETUP-002", FilterStatus.UNKNOWN.value, None, "> 0pp", "percentage_points", "5D relative strength vs Nifty 50 unavailable.")
    elif rs_n5 > Decimal("0"):
        pp = round(float(rs_n5) * 100.0, 4)
        _rec("SETUP-002", FilterStatus.PASS.value, pp, "> 0pp", "percentage_points", f"5D excess return vs Nifty 50 is +{pp:.2f}pp.")
        reasons.append(make_reason(
            "PASS_RS_NIFTY_STRONG",
            message=f"5D excess return +{pp:.2f} percentage points vs Nifty 50.",
            observed_value=pp,
            observed_unit="percentage_points",
            threshold_operator=">",
            threshold_value=0,
            source_feature="rs_excess_nifty_5d",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=False,
            severity=ReasonSeverity.PASS.value,
            method_version=cfg.version,
        ))
    else:
        pp = round(float(rs_n5) * 100.0, 4)
        _rec("SETUP-002", FilterStatus.FAIL.value, pp, "> 0pp", "percentage_points", f"Underperformed Nifty 50 by {pp:.2f}pp over 5 sessions.")
        reasons.append(make_reason(
            "SETUP_RS_NIFTY_FAIL",
            message=f"Stock underperformed Nifty 50 over five sessions ({pp:.2f} percentage points excess return).",
            observed_value=pp,
            observed_unit="percentage_points",
            threshold_operator=">",
            threshold_value=0,
            source_feature="rs_excess_nifty_5d",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider when 5-session excess return vs Nifty 50 turns strictly positive.",
        ))

    # --- SETUP-011 & SETUP-003: Benchmark identity & Sector/peer leadership vs Nifty 50 ---
    btype = str(f.get("benchmark_type") or BenchmarkType.NONE.value)
    bcode = f.get("benchmark_code")
    is_proxy = bool(f.get("benchmark_is_proxy")) or btype == BenchmarkType.PARENT_INDEX_PROXY.value
    peer_cnt = f.get("benchmark_peer_count")
    min_peers = int(sf.get("synthetic_peer_min_count", 3))
    b_excess_n5 = _d((benchmark_info or {}).get("rs_vs_nifty_5d"))

    if btype == BenchmarkType.NONE.value or not bcode:
        _rec("SETUP-011", FilterStatus.UNKNOWN.value, btype, "SECTOR_INDEX_OR_SYNTHETIC_PEERS", "benchmark_type", "Benchmark unresolved.")
        _rec("SETUP-003", FilterStatus.UNKNOWN.value, None, "> 0pp", "percentage_points", "Benchmark excess return unavailable.")
        reasons.append(make_reason(
            "DATA_BENCHMARK_UNRESOLVED",
            message="No official sector index, synthetic peer basket, or parent proxy could be resolved.",
            observed_value=btype,
            observed_unit="benchmark_type",
            threshold_operator="in",
            threshold_value=["SECTOR_INDEX", "SYNTHETIC_INDUSTRY_PEERS"],
            source_feature="benchmark_type",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Re-run after security industry classification and membership data are complete.",
        ))
    elif is_proxy:
        _rec("SETUP-011", FilterStatus.FAIL.value, f"{btype}:{bcode}", "SECTOR_INDEX_OR_SYNTHETIC_PEERS", "benchmark_type", f"Parent-index proxy ({bcode}) cannot satisfy strict sector validation.")
        _rec("SETUP-003", FilterStatus.FAIL.value, float(b_excess_n5 * 100) if b_excess_n5 is not None else None, "> 0pp (non-proxy)", "percentage_points", f"Cannot pass SETUP-003 on parent-index proxy ({bcode}) alone.")
        reasons.append(make_reason(
            "SECTOR_PROXY_USED",
            message=f"Parent broad index '{bcode}' used as proxy because fewer than {min_peers} valid in-universe peers exist; sector score capped at 8/15 and strict candidate blocked (watchlist review only).",
            observed_value={"benchmark_type": btype, "benchmark_code": bcode, "peer_count": peer_cnt},
            observed_unit="benchmark_type",
            threshold_operator="in",
            threshold_value=["SECTOR_INDEX", "SYNTHETIC_INDUSTRY_PEERS"],
            source_feature="benchmark_type",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            severity=ReasonSeverity.WARN.value,
            method_version=cfg.version,
            reconsider_when=f"Requires membership in a selected sector index or >= {min_peers} valid in-universe peers.",
        ))
    else:
        # Official sector index OR synthetic peer basket
        if btype == BenchmarkType.SYNTHETIC_INDUSTRY_PEERS.value and (peer_cnt is None or int(peer_cnt) < min_peers):
            _rec("SETUP-011", FilterStatus.FAIL.value, peer_cnt, f">= {min_peers} peers", "peers", f"Synthetic peer basket has insufficient peers ({peer_cnt} < {min_peers}).")
            _rec("SETUP-003", FilterStatus.UNKNOWN.value, None, "> 0pp", "percentage_points", "Peer basket return incomplete due to insufficient peer count.")
            reasons.append(make_reason(
                "SECTOR_PEER_COUNT_INSUFFICIENT",
                message=f"Synthetic peer basket '{bcode}' has {peer_cnt} valid peers, below required minimum of {min_peers}.",
                observed_value=peer_cnt,
                observed_unit="peers",
                threshold_operator=">=",
                threshold_value=min_peers,
                source_feature="benchmark_peer_count",
                source_snapshot_id=snap_id,
                as_of_session=as_of,
                blocking=True,
                severity=ReasonSeverity.WARN.value,
                method_version=cfg.version,
            ))
        else:
            _rec("SETUP-011", FilterStatus.PASS.value, f"{btype}:{bcode}", "SECTOR_INDEX_OR_SYNTHETIC_PEERS", "benchmark_type", f"Validated non-proxy benchmark {bcode} ({btype}).")
            if btype == BenchmarkType.SYNTHETIC_INDUSTRY_PEERS.value:
                reasons.append(make_reason(
                    "INFO_SYNTHETIC_PEER_BASKET",
                    message=f"Primary benchmark is synthetic in-universe peer basket {bcode} ({peer_cnt} valid peers, subject excluded).",
                    observed_value={"benchmark_code": bcode, "peer_count": peer_cnt},
                    observed_unit="peers",
                    threshold_operator=">=",
                    threshold_value=min_peers,
                    source_feature="benchmark_code",
                    source_snapshot_id=snap_id,
                    as_of_session=as_of,
                    blocking=False,
                    severity=ReasonSeverity.INFO.value,
                    method_version=cfg.version,
                ))
            if b_excess_n5 is None:
                _rec("SETUP-003", FilterStatus.UNKNOWN.value, None, "> 0pp", "percentage_points", f"5D excess return unavailable for {bcode}.")
            elif b_excess_n5 > Decimal("0"):
                bpp = round(float(b_excess_n5) * 100.0, 4)
                _rec("SETUP-003", FilterStatus.PASS.value, bpp, "> 0pp", "percentage_points", f"Primary benchmark {bcode} outperformed Nifty 50 by +{bpp:.2f}pp (5D).")
                reasons.append(make_reason(
                    "PASS_SECTOR_LEADERSHIP",
                    message=f"Primary benchmark {bcode} outperformed Nifty 50 by +{bpp:.2f}pp over 5 sessions.",
                    observed_value=bpp,
                    observed_unit="percentage_points",
                    threshold_operator=">",
                    threshold_value=0,
                    source_feature="benchmark_rs_vs_nifty_5d",
                    source_snapshot_id=snap_id,
                    as_of_session=as_of,
                    blocking=False,
                    severity=ReasonSeverity.PASS.value,
                    method_version=cfg.version,
                ))
            else:
                bpp = round(float(b_excess_n5) * 100.0, 4)
                _rec("SETUP-003", FilterStatus.FAIL.value, bpp, "> 0pp", "percentage_points", f"Primary benchmark {bcode} underperformed Nifty 50 ({bpp:.2f}pp).")
                reasons.append(make_reason(
                    "SECTOR_UNDERPERFORMING_NIFTY",
                    message=f"Primary benchmark {bcode} returned {bpp:.2f} percentage points vs Nifty 50 over 5 sessions (must be > 0).",
                    observed_value=bpp,
                    observed_unit="percentage_points",
                    threshold_operator=">",
                    threshold_value=0,
                    source_feature="benchmark_rs_vs_nifty_5d",
                    source_snapshot_id=snap_id,
                    as_of_session=as_of,
                    blocking=True,
                    method_version=cfg.version,
                    reconsider_when=f"Reconsider when {bcode} outperforms Nifty 50 over five sessions.",
                ))

    # --- SETUP-004: Latest finalized close > 20 EMA ---
    c_abv20 = f.get("close_above_ema20")
    adj_close = _d(f.get("adjusted_close"))
    ema20 = _d(f.get("ema_20"))
    if c_abv20 is None or adj_close is None or ema20 is None:
        _rec("SETUP-004", FilterStatus.UNKNOWN.value, None, "close > ema20", "INR", "20 EMA unavailable.")
    elif c_abv20:
        _rec("SETUP-004", FilterStatus.PASS.value, float(adj_close), float(ema20), "INR", f"Close ₹{float(adj_close):.2f} > 20 EMA ₹{float(ema20):.2f}.")
    else:
        _rec("SETUP-004", FilterStatus.FAIL.value, float(adj_close), float(ema20), "INR", f"Close ₹{float(adj_close):.2f} <= 20 EMA ₹{float(ema20):.2f}.")
        reasons.append(make_reason(
            "SETUP_CLOSE_BELOW_EMA20",
            message=f"Finalized daily close ₹{float(adj_close):.2f} is at or below 20 EMA ₹{float(ema20):.2f}.",
            observed_value=float(adj_close),
            observed_unit="INR",
            threshold_operator=">",
            threshold_value=float(ema20),
            source_feature="close_above_ema20",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider once a completed daily close reclaims 20 EMA.",
        ))

    # --- SETUP-005: 20 EMA rising over 5 sessions ---
    e20_up = f.get("ema20_rising_5d")
    e20_s5 = _d(f.get("ema20_slope_5"))
    if e20_up is None:
        _rec("SETUP-005", FilterStatus.UNKNOWN.value, None, "ema20[t] > ema20[t-5]", "ratio", "20 EMA 5-session slope unavailable.")
    elif e20_up:
        _rec("SETUP-005", FilterStatus.PASS.value, float(e20_s5) if e20_s5 is not None else True, "> 0", "ratio", "20 EMA is rising over the last 5 completed sessions.")
    else:
        _rec("SETUP-005", FilterStatus.FAIL.value, float(e20_s5) if e20_s5 is not None else False, "> 0", "ratio", "20 EMA is flat or falling over the last 5 sessions.")
        reasons.append(make_reason(
            "SETUP_EMA20_NOT_RISING",
            message=f"20 EMA 5-session slope is {float(e20_s5)*100:.3f}% (must be strictly rising > 0%)." if e20_s5 is not None else "20 EMA is not rising over five sessions.",
            observed_value=float(e20_s5) if e20_s5 is not None else 0.0,
            observed_unit="ratio",
            threshold_operator=">",
            threshold_value=0,
            source_feature="ema20_slope_5",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider when 20 EMA turns strictly higher than 5 sessions prior.",
        ))

    # --- SETUP-006: Breakout-session volume >= 1.5x prior 20-session mean ---
    vol_min = Decimal(str(sf.get("breakout_volume_min_ratio", 1.5)))
    vol_r = _d(f.get("volume_ratio_20d_mean"))
    if vol_r is None:
        _rec("SETUP-006", FilterStatus.UNKNOWN.value, None, float(vol_min), "ratio", "20-session volume ratio unavailable.")
    elif vol_r >= vol_min:
        _rec("SETUP-006", FilterStatus.PASS.value, float(vol_r), float(vol_min), "ratio", f"Volume ratio {float(vol_r):.2f}x >= {float(vol_min):.2f}x baseline.")
        reasons.append(make_reason(
            "PASS_VOLUME_EXPANSION",
            message=f"Session volume was {float(vol_r):.2f}x prior 20-session average (>= {float(vol_min):.2f}x).",
            observed_value=float(vol_r),
            observed_unit="ratio",
            threshold_operator=">=",
            threshold_value=float(vol_min),
            source_feature="volume_ratio_20d_mean",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=False,
            severity=ReasonSeverity.PASS.value,
            method_version=cfg.version,
        ))
    else:
        _rec("SETUP-006", FilterStatus.FAIL.value, float(vol_r), float(vol_min), "ratio", f"Volume ratio {float(vol_r):.2f}x < {float(vol_min):.2f}x minimum.")
        reasons.append(make_reason(
            "SETUP_BREAKOUT_VOLUME_BELOW_MIN",
            message=f"Breakout-session volume is {float(vol_r):.2f}x prior 20-session average, below the required {float(vol_min):.2f}x.",
            observed_value=float(vol_r),
            observed_unit="ratio",
            threshold_operator=">=",
            threshold_value=float(vol_min),
            source_feature="volume_ratio_20d_mean",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when=f"Reconsider on a confirmed breakout with volume >= {float(vol_min):.2f}x prior 20-session average.",
        ))

    # --- SETUP-007: Delivery % > stock's own prior 20-session median (UNKNOWN cannot pass!) ---
    deliv_st = str(f.get("delivery_state") or DeliveryState.MISSING_OFFICIAL_DELIVERY.value)
    deliv_pct = _d(f.get("delivery_pct"))
    deliv_med = _d(f.get("delivery_prior_20d_median_pct"))
    deliv_ratio = _d(f.get("delivery_ratio_20d"))

    if deliv_st in {
        DeliveryState.MISSING_OFFICIAL_DELIVERY.value,
        DeliveryState.INSUFFICIENT_HISTORY.value,
        DeliveryState.INVALID_DELIVERY_DATA.value,
    } or deliv_pct is None or deliv_med is None or deliv_ratio is None:
        _rec("SETUP-007", FilterStatus.UNKNOWN.value, deliv_st, "> 1.0x own 20D median", "ratio", f"Delivery confirmation unavailable ({deliv_st}).")
        rcode = "DATA_DELIVERY_MISSING" if deliv_st == DeliveryState.MISSING_OFFICIAL_DELIVERY.value else "DATA_DELIVERY_STALE"
        reasons.append(make_reason(
            rcode,
            message=f"Official NSE delivery confirmation unavailable ({deliv_st}). Missing delivery is never assumed zero or bullish.",
            observed_value=deliv_st,
            observed_unit="delivery_status",
            threshold_operator="==",
            threshold_value="AVAILABLE",
            source_feature="delivery_ratio_20d",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            severity=ReasonSeverity.UNKNOWN.value,
            method_version=cfg.version,
            reconsider_when="Re-run after official NSE security-wise delivery report and 20-session baseline are ingested.",
        ))
    elif deliv_pct > deliv_med:
        _rec("SETUP-007", FilterStatus.PASS.value, float(deliv_ratio), "> 1.0x", "ratio", f"Delivery {float(deliv_pct):.2f}% ({float(deliv_ratio):.2f}x) > own 20D median {float(deliv_med):.2f}%.")
        reasons.append(make_reason(
            "PASS_DELIVERY_CONFIRMATION",
            message=f"Delivery {float(deliv_pct):.2f}% is {float(deliv_ratio):.2f}x stock's own prior-20-session median ({float(deliv_med):.2f}%).",
            observed_value=float(deliv_ratio),
            observed_unit="ratio",
            threshold_operator=">",
            threshold_value=1.0,
            source_feature="delivery_ratio_20d",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=False,
            severity=ReasonSeverity.PASS.value,
            method_version=cfg.version,
        ))
    else:
        _rec("SETUP-007", FilterStatus.FAIL.value, float(deliv_ratio), "> 1.0x", "ratio", f"Delivery {float(deliv_pct):.2f}% ({float(deliv_ratio):.2f}x) <= own 20D median {float(deliv_med):.2f}%.")
        reasons.append(make_reason(
            "SETUP_DELIVERY_BELOW_BASELINE",
            message=f"Delivery {float(deliv_pct):.2f}% is {float(deliv_ratio):.2f}x stock's own 20-session median ({float(deliv_med):.2f}%), not above baseline.",
            observed_value=float(deliv_ratio),
            observed_unit="ratio",
            threshold_operator=">",
            threshold_value=1.0,
            source_feature="delivery_ratio_20d",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider when official delivery percentage exceeds the stock's own 20-session median.",
        ))

    # --- SETUP-008: Higher-high AND higher-low structure positive ---
    ps_st = str(f.get("price_structure_state") or PriceStructureState.INSUFFICIENT_HISTORY.value)
    if ps_st == PriceStructureState.INSUFFICIENT_HISTORY.value:
        _rec("SETUP-008", FilterStatus.UNKNOWN.value, ps_st, PriceStructureState.HIGHER_HIGH_AND_HIGHER_LOW.value, "structure", "Price structure history insufficient.")
    elif ps_st == PriceStructureState.HIGHER_HIGH_AND_HIGHER_LOW.value:
        _rec("SETUP-008", FilterStatus.PASS.value, ps_st, PriceStructureState.HIGHER_HIGH_AND_HIGHER_LOW.value, "structure", "Non-overlapping 5-session HH & HL structure confirmed.")
        if c_abv20 and e20_up:
            reasons.append(make_reason(
                "PASS_TREND_AND_STRUCTURE",
                message="Close above rising 20 EMA with positive 5-session higher-high and higher-low structure.",
                observed_value=ps_st,
                observed_unit="structure",
                threshold_operator="==",
                threshold_value=PriceStructureState.HIGHER_HIGH_AND_HIGHER_LOW.value,
                source_feature="price_structure_state",
                source_snapshot_id=snap_id,
                as_of_session=as_of,
                blocking=False,
                severity=ReasonSeverity.PASS.value,
                method_version=cfg.version,
            ))
    else:
        _rec("SETUP-008", FilterStatus.FAIL.value, ps_st, PriceStructureState.HIGHER_HIGH_AND_HIGHER_LOW.value, "structure", f"Price structure is {ps_st} (both HH and HL required).")
        reasons.append(make_reason(
            "SETUP_HH_HL_NOT_POSITIVE",
            message=f"Price structure state is {ps_st}; both higher high and higher low over non-overlapping 5-session windows are required.",
            observed_value=ps_st,
            observed_unit="structure",
            threshold_operator="==",
            threshold_value=PriceStructureState.HIGHER_HIGH_AND_HIGHER_LOW.value,
            source_feature="price_structure_state",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider once both higher-high and higher-low structure turn positive.",
        ))

    # --- SETUP-009: Confirmed daily close above valid prior reference ---
    bk_state = str(f.get("breakout_state") or BreakoutState.DATA_INCOMPLETE.value)
    bk_type = f.get("breakout_type")
    bk_ref = _d(f.get("breakout_reference_level"))
    bk_dist = _d(f.get("breakout_distance_pct"))
    max_near = Decimal(str(sf.get("pre_breakout_watchlist_max_distance_pct", 2.0)))
    max_chase = Decimal(str(sf.get("no_chase_max_distance_pct", 2.0)))
    allowed_bk_types = set(sf.get("allowed_breakout_types", ["RANGE_5_20D", "HIGH_20D", "HIGH_50D", "HIGH_52W"]))

    is_confirmed_bk = (
        bk_state == BreakoutState.CONFIRMED_DAILY_BREAKOUT.value
        and bk_type in allowed_bk_types
    )
    is_close_above_unconf_vol = (
        bk_state == BreakoutState.CLOSE_ABOVE_LEVEL_UNCONFIRMED_VOLUME.value
        and bk_type in allowed_bk_types
    )
    is_pre_breakout_prox = (
        bk_state in {BreakoutState.APPROACHING_LEVEL.value, BreakoutState.INTRADAY_PENETRATION_ONLY.value}
        and bk_dist is not None
        and (-max_near <= bk_dist <= Decimal("0.10"))
    )

    if bk_state == BreakoutState.DATA_INCOMPLETE.value:
        _rec("SETUP-009", FilterStatus.UNKNOWN.value, bk_state, "CONFIRMED_DAILY_BREAKOUT", "breakout_state", "Breakout references incomplete.")
    elif is_confirmed_bk:
        _rec("SETUP-009", FilterStatus.PASS.value, f"{bk_type}:{bk_state}", "CONFIRMED_DAILY_BREAKOUT", "breakout_state", f"Confirmed {bk_type} breakout +{float(bk_dist or 0):.2f}% above ₹{float(bk_ref or 0):.2f}.")
        reasons.append(make_reason(
            "PASS_CONFIRMED_BREAKOUT",
            message=f"Confirmed {bk_type} breakout closed +{float(bk_dist or 0):.2f}% above prior reference ₹{float(bk_ref or 0):.2f}.",
            observed_value={"type": bk_type, "reference_level": float(bk_ref or 0), "distance_pct": float(bk_dist or 0)},
            observed_unit="percent",
            threshold_operator="==",
            threshold_value="CONFIRMED_DAILY_BREAKOUT",
            source_feature="breakout_state",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=False,
            severity=ReasonSeverity.PASS.value,
            method_version=cfg.version,
        ))
        if bk_dist is not None and bk_dist > max_chase:
            reasons.append(make_reason(
                "EXTENDED_FROM_BREAKOUT_REFERENCE",
                message=f"EOD close is +{float(bk_dist):.2f}% above breakout reference ₹{float(bk_ref or 0):.2f}, exceeding the +{float(max_chase):.1f}% Phase 5 no-chase guideline.",
                observed_value=float(bk_dist),
                observed_unit="percent",
                threshold_operator="<=",
                threshold_value=float(max_chase),
                source_feature="breakout_distance_pct",
                source_snapshot_id=snap_id,
                as_of_session=as_of,
                blocking=False,
                severity=ReasonSeverity.WARN.value,
                method_version=cfg.version,
            ))
    elif is_close_above_unconf_vol:
        _rec("SETUP-009", FilterStatus.FAIL.value, bk_state, "CONFIRMED_DAILY_BREAKOUT", "breakout_state", "Closed above resistance without required >=1.5x breakout volume.")
        reasons.append(make_reason(
            "SETUP_BREAKOUT_NOT_CONFIRMED",
            message=f"Daily close exceeded {bk_type} reference ₹{float(bk_ref or 0):.2f}, but breakout volume did not confirm (state={bk_state}).",
            observed_value=bk_state,
            observed_unit="breakout_state",
            threshold_operator="==",
            threshold_value="CONFIRMED_DAILY_BREAKOUT",
            source_feature="breakout_state",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider on a confirmed close above resistance with >= 1.5x prior 20-session volume.",
        ))
    elif is_pre_breakout_prox:
        _rec("SETUP-009", FilterStatus.FAIL.value, f"{bk_state} ({float(bk_dist):.2f}%)", "CONFIRMED_DAILY_BREAKOUT", "breakout_state", f"Within {abs(float(bk_dist)):.2f}% below prior resistance — pre-breakout watchlist only.")
        reasons.append(make_reason(
            "INFO_PRE_BREAKOUT_PROXIMITY",
            message=f"Trading {abs(float(bk_dist)):.2f}% below {bk_type} reference ₹{float(bk_ref or 0):.2f} (pre-breakout proximity; daily breakout not yet confirmed).",
            observed_value=float(bk_dist),
            observed_unit="percent",
            threshold_operator="between",
            threshold_value=[-float(max_near), 0.0],
            source_feature="breakout_distance_pct",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=False,
            severity=ReasonSeverity.INFO.value,
            method_version=cfg.version,
        ))
    else:
        _rec("SETUP-009", FilterStatus.FAIL.value, f"{bk_state} ({float(bk_dist):.2f}%)" if bk_dist is not None else bk_state, "CONFIRMED_DAILY_BREAKOUT", "breakout_state", "No confirmed breakout and not within 2% pre-breakout band.")
        rcode = "SETUP_TOO_FAR_FROM_BREAKOUT" if (bk_dist is not None and bk_dist < -max_near) else "SETUP_BREAKOUT_NOT_CONFIRMED"
        reasons.append(make_reason(
            rcode,
            message=f"No confirmed daily breakout (state={bk_state}, distance={f'{float(bk_dist):.2f}%' if bk_dist is not None else 'N/A'} from ₹{float(bk_ref or 0):.2f}).",
            observed_value=float(bk_dist) if bk_dist is not None else bk_state,
            observed_unit="percent",
            threshold_operator="==",
            threshold_value="CONFIRMED_DAILY_BREAKOUT",
            source_feature="breakout_state",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider when price approaches within 2% of or closes cleanly above a valid prior resistance reference.",
        ))

    # --- SETUP-010: No active un-reclaimed failed breakout ---
    failed_bk = bool(f.get("failed_breakout_active")) or bk_state == BreakoutState.FAILED_BREAKOUT.value
    if bk_state == BreakoutState.DATA_INCOMPLETE.value:
        _rec("SETUP-010", FilterStatus.UNKNOWN.value, "DATA_INCOMPLETE", "NO_FAILED_BREAKOUT", "boolean", "Cannot verify failed-breakout status.")
    elif failed_bk:
        _rec("SETUP-010", FilterStatus.FAIL.value, True, False, "boolean", "Active failed breakout detected — invalidates setup (never generates short signal).")
        reasons.append(make_reason(
            "SETUP_FAILED_BREAKOUT_ACTIVE",
            message="Active failed breakout detected: a prior confirmed breakout closed back below its reference level minus buffer. Setup invalidated (no reversal signal generated).",
            observed_value=True,
            observed_unit="boolean",
            threshold_operator="==",
            threshold_value=False,
            source_feature="failed_breakout_active",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider only after a fresh base forms and a new confirmed daily breakout clears resistance.",
        ))
    else:
        _rec("SETUP-010", FilterStatus.PASS.value, False, False, "boolean", "No active failed-breakout invalidation.")

    # --- SETUP-012: Market regime not RISK_OFF and not WEAK_MARKET ---
    regime = str((market_regime_snap or {}).get("regime") or MarketRegime.DATA_INCOMPLETE.value)
    suppress_risk_off = bool(ms.get("risk_off_suppresses_candidate", True))
    suppress_weak = bool(ms.get("weak_market_suppresses_candidate", True))

    if regime == MarketRegime.DATA_INCOMPLETE.value:
        _rec("SETUP-012", FilterStatus.UNKNOWN.value, regime, "NOT_RISK_OFF_OR_WEAK", "regime", "Market regime is DATA_INCOMPLETE.")
        reasons.append(make_reason(
            "DATA_INDEX_MISSING",
            message="Market regime is DATA_INCOMPLETE due to missing Nifty 50 features or low breadth coverage.",
            observed_value=regime,
            observed_unit="regime",
            threshold_operator="!=",
            threshold_value="DATA_INCOMPLETE",
            source_feature="market_regime",
            source_snapshot_id=(market_regime_snap or {}).get("snapshot_id"),
            as_of_session=as_of,
            blocking=True,
            severity=ReasonSeverity.UNKNOWN.value,
            method_version=cfg.version,
            reconsider_when="Re-run after all 10 index series and >=90% breadth coverage are available.",
        ))
    elif (regime == MarketRegime.RISK_OFF.value and suppress_risk_off) or (regime == MarketRegime.WEAK_MARKET.value and suppress_weak):
        _rec("SETUP-012", FilterStatus.FAIL.value, regime, "NOT_RISK_OFF_OR_WEAK", "regime", f"Market regime {regime} suppresses new long candidate promotion.")
        reasons.append(make_reason(
            "MARKET_RISK_OFF_SUPPRESSION",
            message=f"Market regime is {regime}, which suppresses promotion of new long candidates to watchlist-only.",
            observed_value=regime,
            observed_unit="regime",
            threshold_operator="not_in",
            threshold_value=["RISK_OFF", "WEAK_MARKET"],
            source_feature="market_regime",
            source_snapshot_id=(market_regime_snap or {}).get("snapshot_id"),
            as_of_session=as_of,
            blocking=True,
            severity=ReasonSeverity.BLOCK.value if regime == MarketRegime.RISK_OFF.value else ReasonSeverity.WARN.value,
            method_version=cfg.version,
            reconsider_when="Reconsider once Nifty 50 and selected-universe breadth recover out of WEAK_MARKET/RISK_OFF.",
        ))
    else:
        _rec("SETUP-012", FilterStatus.PASS.value, regime, "NOT_RISK_OFF_OR_WEAK", "regime", f"Market regime {regime} permits candidate screening.")

    setup_1_to_10_passed = all(
        filters[f"SETUP-{i:03d}"]["status"] == FilterStatus.PASS.value for i in range(1, 11)
    )
    all_12_passed = setup_1_to_10_passed and (
        filters["SETUP-011"]["status"] == FilterStatus.PASS.value
        and filters["SETUP-012"]["status"] == FilterStatus.PASS.value
    )
    delivery_missing = filters["SETUP-007"]["status"] == FilterStatus.UNKNOWN.value
    market_suppressed = filters["SETUP-012"]["status"] == FilterStatus.FAIL.value
    market_incomplete = filters["SETUP-012"]["status"] == FilterStatus.UNKNOWN.value
    proxy_blocked_sector = is_proxy

    return {
        "filters": filters,
        "reasons": reasons,
        "setup_1_to_10_passed": setup_1_to_10_passed,
        "all_12_passed": all_12_passed,
        "is_pre_breakout_proximity": is_pre_breakout_prox,
        "delivery_missing": delivery_missing,
        "market_suppressed": market_suppressed,
        "market_incomplete": market_incomplete,
        "proxy_blocked_sector": proxy_blocked_sector,
    }
