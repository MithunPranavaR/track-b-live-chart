"""Market Regime, Selected-Universe Breadth & 10-Index Leadership Engine (Phase 2).

STRICT RULES:
- Uses ONLY the 10 configured Nifty indices and breadth calculated from their deduplicated union.
- NEVER claims all-NSE breadth (explicitly labelled Selected 10-Index Universe Breadth).
- ZERO India VIX, ZERO ATR, ZERO 'High Volatility' regime.
- Market Score is fixed at 10 points (4 Nifty trend + 4 selected-universe breadth + 2 cross-index confirmation).
- RISK_OFF blocks new long entries regardless of any stock's individual score.
"""
from __future__ import annotations

import statistics
from typing import Any

from app.services.nse_swing.config_loader import (
    ALLOWED_INDICES,
    INDEX_METADATA,
    SECTOR_INDEX_CODES,
    get_catalog_sector_index_codes,
    get_index_meta,
)
from app.services.nse_swing.feature_engine import _ema_series

REGIME_BEHAVIOR: dict[str, str] = {
    "STRONG_UPTREND": "Normal candidate flow — confirmed daily breakouts with strong volume and sector leadership permitted.",
    "BROAD_RECOVERY": "Prioritize sector leaders and early confirmed breakouts with expanding breadth.",
    "SIDEWAYS_MIXED": "Selective mode — require stronger breakout and volume confirmation; expect fewer candidates.",
    "WEAK_MARKET": "Defensive mode — suppress aggressive long entries; borderline setups remain watchlist-only.",
    "RISK_OFF": "HARD ENTRY BLOCK (MKT-001) — new long trade plans are blocked until market structure stabilizes.",
}


def _index_metrics_from_bars(code: str, bars: list[dict[str, Any]]) -> dict[str, Any]:
    meta = get_index_meta(code)
    ordered = sorted(bars, key=lambda b: b["trade_date"])
    if not ordered:
        return {
            "index_code": code,
            "display_name": meta["display_name"],
            "index_kind": meta["index_kind"],
            "available": False,
            "close": None,
            "returns": {"1d": None, "3d": None, "5d": None, "10d": None},
            "above_ema20": False,
            "above_ema50": False,
            "ema20_rising": False,
            "ema50_rising": False,
        }
    closes = [float(b["close"]) for b in ordered]
    n = len(closes)

    def _ret(k: int) -> float | None:
        if n <= k or closes[-1 - k] <= 0:
            return None
        return round((closes[-1] / closes[-1 - k]) - 1.0, 6)

    ema20_s = _ema_series(closes, 20)
    ema50_s = _ema_series(closes, 50)
    ema20 = ema20_s[-1]
    ema50 = ema50_s[-1]
    ema20_prev = ema20_s[-6] if n >= 6 else None
    ema50_prev = ema50_s[-6] if n >= 6 else None

    return {
        "index_code": code,
        "display_name": meta["display_name"],
        "index_kind": meta["index_kind"],
        "available": True,
        "as_of_date": ordered[-1]["trade_date"].isoformat(),
        "close": round(closes[-1], 2),
        "returns": {
            "1d": _ret(1),
            "3d": _ret(3),
            "5d": _ret(5),
            "10d": _ret(10),
        },
        "ema_20": round(ema20, 2) if ema20 else None,
        "ema_50": round(ema50, 2) if ema50 else None,
        "above_ema20": (ema20 is not None and closes[-1] > ema20),
        "above_ema50": (ema50 is not None and closes[-1] > ema50),
        "ema20_rising": (ema20 is not None and ema20_prev is not None and ema20 > ema20_prev),
        "ema50_rising": (ema50 is not None and ema50_prev is not None and ema50 > ema50_prev),
    }


def compute_market_regime_and_breadth(
    index_bars_by_code: dict[str, list[dict[str, Any]]],
    stock_features_by_symbol: dict[str, dict[str, Any]],
    universe_members: list[dict[str, Any]],
    *,
    broad_positive_pct_above_ema20: float = 0.60,
    positive_ad_ratio: float = 1.50,
) -> dict[str, Any]:
    """Compute complete Market Regime, Active-Index Leadership, Selected-Universe Breadth & Sector Benchmarks."""
    # 1. Active Index Trend & Performance (defaults to 10 core indices; automatically includes any dynamically added indices)
    active_codes = list(index_bars_by_code.keys()) if index_bars_by_code else list(ALLOWED_INDICES)
    if "NIFTY_50" not in active_codes:
        active_codes.insert(0, "NIFTY_50")
    all_sector_codes = SECTOR_INDEX_CODES | get_catalog_sector_index_codes()

    idx_reports: dict[str, dict[str, Any]] = {}
    for code in active_codes:
        idx_reports[code] = _index_metrics_from_bars(code, index_bars_by_code.get(code, []))

    nifty = idx_reports["NIFTY_50"]
    nifty_5d = nifty["returns"]["5d"]

    # 2. Deduplicated Selected-Universe Breadth (each unique security counted ONCE)
    advances = 0
    declines = 0
    unchanged = 0
    above_ema20 = 0
    above_ema50 = 0
    valid_breadth_n = 0
    new_20d_highs = 0
    new_20d_lows = 0
    new_52w_highs = 0
    new_52w_lows = 0
    eq_wt_1d: list[float] = []
    eq_wt_5d: list[float] = []

    for m in universe_members:
        sym = m["symbol"]
        feat = stock_features_by_symbol.get(sym)
        if not feat or feat.get("history_sessions", 0) < 20:
            continue
        valid_breadth_n += 1
        r1 = (feat.get("returns") or {}).get("1d")
        r5 = (feat.get("returns") or {}).get("5d")
        if r1 is not None:
            eq_wt_1d.append(r1)
            if r1 > 0.0005:
                advances += 1
            elif r1 < -0.0005:
                declines += 1
            else:
                unchanged += 1
        if r5 is not None:
            eq_wt_5d.append(r5)
        ma = feat.get("moving_averages") or {}
        if ma.get("close_above_ema20"):
            above_ema20 += 1
        if ma.get("close_above_ema50"):
            above_ema50 += 1
        bk = feat.get("breakout") or {}
        lc = feat.get("last_close") or 0.0
        if bk.get("prior_20d_high") and lc > bk["prior_20d_high"]:
            new_20d_highs += 1
        if bk.get("prior_20d_low") and lc < bk["prior_20d_low"]:
            new_20d_lows += 1
        if bk.get("prior_52w_high") and lc > bk["prior_52w_high"]:
            new_52w_highs += 1
        if bk.get("prior_52w_low") and lc < bk["prior_52w_low"]:
            new_52w_lows += 1

    pct_above_ema20 = round(above_ema20 / valid_breadth_n, 4) if valid_breadth_n else 0.0
    pct_above_ema50 = round(above_ema50 / valid_breadth_n, 4) if valid_breadth_n else 0.0
    ad_ratio = round(advances / max(1, declines), 3) if valid_breadth_n else 0.0

    # 3. Per-Index Breadth & Broad vs Concentrated Participation Diagnostic
    for code in active_codes:
        members_in_idx = [m for m in universe_members if code in (m.get("memberships") or [])]
        m_valid = 0
        m_abv20 = 0
        m_adv = 0
        m_dec = 0
        m_20h = 0
        m_52h = 0
        for m in members_in_idx:
            feat = stock_features_by_symbol.get(m["symbol"])
            if not feat or feat.get("history_sessions", 0) < 20:
                continue
            m_valid += 1
            if (feat.get("moving_averages") or {}).get("close_above_ema20"):
                m_abv20 += 1
            r1 = (feat.get("returns") or {}).get("1d")
            if r1 is not None:
                if r1 > 0.0005:
                    m_adv += 1
                elif r1 < -0.0005:
                    m_dec += 1
            bk = feat.get("breakout") or {}
            lc = feat.get("last_close") or 0.0
            if bk.get("prior_20d_high") and lc > bk["prior_20d_high"]:
                m_20h += 1
            if bk.get("prior_52w_high") and lc > bk["prior_52w_high"]:
                m_52h += 1

        pct_m_20 = round(m_abv20 / m_valid, 4) if m_valid else 0.0
        idx_r5 = idx_reports[code]["returns"]["5d"]
        rel_vs_nifty_5d = round(idx_r5 - nifty_5d, 6) if (idx_r5 is not None and nifty_5d is not None) else None
        # Broad vs concentrated participation check
        if idx_r5 is not None and idx_r5 > 0 and pct_m_20 >= 0.55:
            participation = "BROAD_PARTICIPATION"
        elif idx_r5 is not None and idx_r5 > 0 and pct_m_20 < 0.45:
            participation = "CONCENTRATED_IN_FEW_WEIGHTS"
        elif idx_r5 is not None and idx_r5 < 0 and pct_m_20 < 0.40:
            participation = "BROAD_WEAKNESS"
        else:
            participation = "MIXED_PARTICIPATION"

        idx_reports[code].update({
            "member_count": len(members_in_idx),
            "valid_member_count": m_valid,
            "members_above_ema20_count": m_abv20,
            "members_above_ema20_pct": pct_m_20,
            "advances": m_adv,
            "declines": m_dec,
            "new_20d_highs": m_20h,
            "new_52w_highs": m_52h,
            "rs_vs_nifty_5d": rel_vs_nifty_5d,
            "participation_quality": participation,
        })

    # Leadership ranking across active indices by 5D return
    ranked_codes = sorted(
        active_codes,
        key=lambda c: idx_reports[c]["returns"]["5d"] if idx_reports[c]["returns"]["5d"] is not None else -999.0,
        reverse=True,
    )
    for rk, code in enumerate(ranked_codes, start=1):
        idx_reports[code]["leadership_rank"] = rk

    # 4. Fixed 10-Point Market Score (4 Nifty trend + 4 selected-universe breadth + 2 cross-index confirmation)
    nifty_strong = nifty["above_ema20"] and nifty["above_ema50"] and nifty["ema20_rising"] and nifty["ema50_rising"]
    nifty_weak = (not nifty["above_ema20"]) and (not nifty["above_ema50"]) and (not nifty["ema20_rising"])
    nifty_trend_pts = 4 if nifty_strong else (0 if nifty_weak else 2)

    if pct_above_ema20 > broad_positive_pct_above_ema20 and ad_ratio > positive_ad_ratio:
        breadth_pts = 4
    elif pct_above_ema20 < 0.35 and ad_ratio < 0.70:
        breadth_pts = 0
    else:
        breadth_pts = 2

    n_active_indices = max(1, len(active_codes))
    positive_indices_cnt = sum(
        1 for c in active_codes
        if idx_reports[c]["above_ema20"] and (idx_reports[c]["ema20_rising"] or (idx_reports[c]["returns"]["5d"] or 0.0) > 0)
    )
    weak_indices_cnt = sum(
        1 for c in active_codes
        if (not idx_reports[c]["above_ema20"]) and ((idx_reports[c]["returns"]["5d"] or 0.0) < -0.015)
    )
    pos_ratio = positive_indices_cnt / n_active_indices
    weak_ratio = weak_indices_cnt / n_active_indices
    if pos_ratio >= 0.60:
        cross_idx_pts = 2
    elif pos_ratio <= 0.20:
        cross_idx_pts = 0
    else:
        cross_idx_pts = 1

    market_score = float(nifty_trend_pts + breadth_pts + cross_idx_pts)

    # 5. Market Regime Classification (NO India VIX, NO Volatility regime)
    nifty_5d_val = nifty_5d or 0.0
    if (nifty_5d_val <= -0.025 and pct_above_ema20 < 0.30) or (weak_ratio >= 0.70 and ad_ratio < 0.50):
        regime = "RISK_OFF"
    elif nifty_strong and pct_above_ema20 > broad_positive_pct_above_ema20 and ad_ratio >= 1.2:
        regime = "STRONG_UPTREND"
    elif (nifty["above_ema20"] or nifty["ema20_rising"]) and ad_ratio >= 1.15 and pos_ratio >= 0.50:
        regime = "BROAD_RECOVERY"
    elif nifty_weak and pct_above_ema20 < 0.45:
        regime = "WEAK_MARKET"
    else:
        regime = "SIDEWAYS_MIXED"

    # 6. Sector & In-Universe Synthetic Peer Baskets Performance Map (for 15-pt Sector category!)
    benchmark_perf: dict[str, dict[str, Any]] = {}
    for code in active_codes:
        ir = idx_reports[code]
        benchmark_perf[code] = {
            "benchmark_id": code,
            "display_name": ir["display_name"],
            "benchmark_type": "SECTOR_INDEX" if code in all_sector_codes else "BROAD_INDEX",
            "return_1d": ir["returns"]["1d"],
            "return_3d": ir["returns"]["3d"],
            "return_5d": ir["returns"]["5d"],
            "return_10d": ir["returns"]["10d"],
            "rs_vs_nifty_5d": ir["rs_vs_nifty_5d"],
            "above_ema20": ir["above_ema20"],
            "above_ema50": ir["above_ema50"],
            "ema20_rising": ir["ema20_rising"],
            "peers_above_ema20_pct": ir["members_above_ema20_pct"],
            "advances": ir["advances"],
            "declines": ir["declines"],
            "peer_count": ir["valid_member_count"],
        }

    # Build equal-weight in-universe synthetic peer baskets by industry (strictly >=3 valid peers)
    by_industry: dict[str, list[dict[str, Any]]] = {}
    for m in universe_members:
        ind = (m.get("industry") or "").strip()
        if ind and m["symbol"] in stock_features_by_symbol and stock_features_by_symbol[m["symbol"]].get("history_sessions", 0) >= 20:
            by_industry.setdefault(ind.upper(), []).append(m)

    import re
    for ind_u, ind_members in by_industry.items():
        if len(ind_members) < 3:
            continue
        bid = f"PEER_BASKET:{re.sub(r'[^A-Z0-9]+', '_', ind_u).strip('_')}"
        r1s = [stock_features_by_symbol[m["symbol"]]["returns"]["1d"] for m in ind_members if stock_features_by_symbol[m["symbol"]]["returns"]["1d"] is not None]
        r3s = [stock_features_by_symbol[m["symbol"]]["returns"]["3d"] for m in ind_members if stock_features_by_symbol[m["symbol"]]["returns"]["3d"] is not None]
        r5s = [stock_features_by_symbol[m["symbol"]]["returns"]["5d"] for m in ind_members if stock_features_by_symbol[m["symbol"]]["returns"]["5d"] is not None]
        r10s = [stock_features_by_symbol[m["symbol"]]["returns"]["10d"] for m in ind_members if stock_features_by_symbol[m["symbol"]]["returns"]["10d"] is not None]
        avg_5d = round(sum(r5s) / len(r5s), 6) if r5s else None
        p_abv20 = sum(1 for m in ind_members if stock_features_by_symbol[m["symbol"]]["moving_averages"]["close_above_ema20"])
        p_abv50 = sum(1 for m in ind_members if stock_features_by_symbol[m["symbol"]]["moving_averages"]["close_above_ema50"])
        p_adv = sum(1 for v in r1s if v > 0.0005)
        p_dec = sum(1 for v in r1s if v < -0.0005)
        pct20 = round(p_abv20 / len(ind_members), 4)
        pct50 = round(p_abv50 / len(ind_members), 4)
        benchmark_perf[bid] = {
            "benchmark_id": bid,
            "display_name": f"Peer Basket: {ind_members[0]['industry']}",
            "benchmark_type": "SYNTHETIC_PEER_BASKET",
            "peer_symbols": sorted(m["symbol"] for m in ind_members),
            "peer_count": len(ind_members),
            "return_1d": round(sum(r1s) / len(r1s), 6) if r1s else None,
            "return_3d": round(sum(r3s) / len(r3s), 6) if r3s else None,
            "return_5d": avg_5d,
            "return_10d": round(sum(r10s) / len(r10s), 6) if r10s else None,
            "rs_vs_nifty_5d": round(avg_5d - nifty_5d, 6) if (avg_5d is not None and nifty_5d is not None) else None,
            "above_ema20": pct20 >= 0.50,
            "above_ema50": pct50 >= 0.50,
            "ema20_rising": (avg_5d or 0.0) > 0,
            "peers_above_ema20_pct": pct20,
            "advances": p_adv,
            "declines": p_dec,
        }

    # Rank sector & peer benchmarks for leadership summary
    sector_leaders = sorted(
        [v for v in benchmark_perf.values() if v["benchmark_type"] in {"SECTOR_INDEX", "SYNTHETIC_PEER_BASKET"} and v["rs_vs_nifty_5d"] is not None],
        key=lambda x: x["rs_vs_nifty_5d"],
        reverse=True,
    )

    return {
        "regime": regime,
        "permitted_behavior": REGIME_BEHAVIOR[regime],
        "risk_off_block_active": regime == "RISK_OFF",
        "india_vix_used": False,
        "atr_used": False,
        "market_score": market_score,
        "market_score_breakdown": {
            "nifty_50_trend": {"earned": nifty_trend_pts, "max": 4},
            "selected_universe_breadth": {"earned": breadth_pts, "max": 4},
            "cross_index_confirmation": {"earned": cross_idx_pts, "max": 2},
        },
        "selected_universe_breadth": {
            "scope_disclaimer": f"Breadth computed strictly across the deduplicated union of the {len(active_codes)} active Nifty indices (NOT all NSE stocks).",
            "valid_constituents": valid_breadth_n,
            "advances": advances,
            "declines": declines,
            "unchanged": unchanged,
            "advance_decline_ratio": ad_ratio,
            "pct_above_ema20": pct_above_ema20,
            "pct_above_ema50": pct_above_ema50,
            "new_20d_highs": new_20d_highs,
            "new_20d_lows": new_20d_lows,
            "new_52w_highs": new_52w_highs,
            "new_52w_lows": new_52w_lows,
            "equal_weight_1d_return": round(statistics.mean(eq_wt_1d), 6) if eq_wt_1d else None,
            "equal_weight_5d_return": round(statistics.mean(eq_wt_5d), 6) if eq_wt_5d else None,
        },
        "indices": [idx_reports[c] for c in active_codes],
        "indices_by_code": idx_reports,
        "benchmark_performance": benchmark_perf,
        "sector_leadership": sector_leaders,
    }
