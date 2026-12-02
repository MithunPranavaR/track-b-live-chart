"""Primary Benchmark Resolution & Point-in-Time Synthetic Peer-Basket Engine (Phase 2 Section 8).

Non-negotiable rules:
1. Comparator hierarchy:
   - Tier 1: Official selected Sector Index matching official industry classification (`SECTOR_INDEX`).
   - Tier 2: Synthetic in-universe industry peer basket (`SYNTHETIC_INDUSTRY_PEERS`) with >=3 valid peers
             EXCLUDING the subject stock itself, using point-in-time memberships & industry classification.
   - Tier 3: Parent selected broad index (`PARENT_INDEX_PROXY`) clearly labelled as a proxy, NEVER sector.
   - Tier 4: `NONE` if no reliable comparator exists.
2. Peer-basket return construction (Section 8.2):
   - Calculate each peer's 1-session adjusted return for every session in the horizon.
   - Equal-weight valid peer 1-session returns per session.
   - Require >= minimum_valid_peer_count (3) valid peers on EVERY session in the requested horizon.
   - Compound daily basket returns for 3/5/10/20 sessions: prod(1 + r_day) - 1.
   - NEVER include the subject stock in its own peer-basket return.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.market_features.contracts import BenchmarkType, FeatureStatus
from app.services.nse_swing.config_loader import BROAD_INDEX_CODES, SECTOR_INDEX_CODES

INDUSTRY_TO_SECTOR_INDEX: dict[str, str] = {
    "BANK": "NIFTY_BANK",
    "BANKS": "NIFTY_BANK",
    "BANKING": "NIFTY_BANK",
    "FINANCIAL SERVICES": "NIFTY_FINANCIAL_SERVICES",
    "NBFC": "NIFTY_FINANCIAL_SERVICES",
    "INSURANCE": "NIFTY_FINANCIAL_SERVICES",
    "INFORMATION TECHNOLOGY": "NIFTY_IT",
    "IT": "NIFTY_IT",
    "SOFTWARE": "NIFTY_IT",
    "AUTOMOBILE AND AUTO COMPONENTS": "NIFTY_AUTO",
    "AUTOMOBILES": "NIFTY_AUTO",
    "AUTO": "NIFTY_AUTO",
    "HEALTHCARE": "NIFTY_PHARMA",
    "PHARMACEUTICALS": "NIFTY_PHARMA",
    "PHARMA": "NIFTY_PHARMA",
    "METALS & MINING": "NIFTY_METAL",
    "METALS AND MINING": "NIFTY_METAL",
    "METALS": "NIFTY_METAL",
}

BROAD_PRIORITY: tuple[str, ...] = (
    "NIFTY_50",
    "NIFTY_NEXT_50",
    "NIFTY_MIDCAP_150",
    "NIFTY_SMALLCAP_250",
)


def normalize_industry_key(industry: str | None) -> str:
    raw = (industry or "").strip().upper()
    return re.sub(r"[^A-Z0-9]+", "_", raw).strip("_")


def resolve_primary_benchmark_p2(
    member: dict[str, Any],
    all_members: list[dict[str, Any]],
    *,
    min_peers: int = 3,
    allow_parent_proxy: bool = True,
) -> dict[str, Any]:
    """Deterministically resolve the primary benchmark using official industry mapping and point-in-time memberships."""
    memberships = list(member.get("memberships") or [])
    industry = (member.get("industry") or "").strip()
    ind_upper = industry.upper()
    ind_key = normalize_industry_key(industry)

    sector_memberships = sorted([m for m in memberships if m in SECTOR_INDEX_CODES])

    # Tier 1: Official Selected Sector Index matched deterministically via official industry mapping
    if len(sector_memberships) == 1:
        chosen = sector_memberships[0]
        return {
            "benchmark_type": BenchmarkType.SECTOR_INDEX.value,
            "benchmark_code": chosen,
            "is_proxy": False,
            "peer_security_ids": [],
            "peer_symbols": [],
            "peer_count": None,
            "alternative_benchmarks": [m for m in memberships if m != chosen],
            "resolution_reason": f"PRIMARY_SECTOR_INDEX:{chosen}",
            "industry_key": ind_key,
        }

    if len(sector_memberships) > 1:
        preferred = INDUSTRY_TO_SECTOR_INDEX.get(ind_upper)
        if preferred and preferred in sector_memberships:
            chosen = preferred
            reason = f"PRIMARY_SECTOR_INDEX:{chosen}:INDUSTRY_MATCH({ind_upper})"
        else:
            # Deterministic lexical / domain-specific ordering (never arbitrary list order!)
            sector_priority = (
                "NIFTY_BANK",
                "NIFTY_FINANCIAL_SERVICES",
                "NIFTY_IT",
                "NIFTY_AUTO",
                "NIFTY_PHARMA",
                "NIFTY_METAL",
            )
            chosen = next((s for s in sector_priority if s in sector_memberships), sector_memberships[0])
            reason = f"PRIMARY_SECTOR_INDEX:{chosen}:DETERMINISTIC_MULTI_SECTOR({','.join(sector_memberships)})"
        return {
            "benchmark_type": BenchmarkType.SECTOR_INDEX.value,
            "benchmark_code": chosen,
            "is_proxy": False,
            "peer_security_ids": [],
            "peer_symbols": [],
            "peer_count": None,
            "alternative_benchmarks": [m for m in memberships if m != chosen],
            "resolution_reason": reason,
            "industry_key": ind_key,
        }

    # Tier 2: Synthetic In-Universe Industry Peer Basket (strictly excluding subject stock!)
    subject_id = member.get("instrument_id")
    subject_sym = member.get("symbol")
    if ind_key:
        peers = [
            m
            for m in all_members
            if m.get("instrument_id")
            and normalize_industry_key(m.get("industry")) == ind_key
            and m.get("instrument_id") != subject_id
            and m.get("symbol") != subject_sym
        ]
        if len(peers) >= min_peers:
            basket_code = f"PEER_BASKET:{ind_key}"
            return {
                "benchmark_type": BenchmarkType.SYNTHETIC_INDUSTRY_PEERS.value,
                "benchmark_code": basket_code,
                "is_proxy": False,
                "peer_security_ids": sorted(str(p["instrument_id"]) for p in peers),
                "peer_symbols": sorted(str(p["symbol"]) for p in peers),
                "peer_count": len(peers),
                "alternative_benchmarks": memberships,
                "resolution_reason": f"SYNTHETIC_PEER_BASKET:{ind_key}:PEERS={len(peers)}",
                "industry_key": ind_key,
            }

    # Tier 3: Parent-Index Proxy (explicitly labelled proxy, NEVER called a sector index!)
    if allow_parent_proxy:
        broad_members = [m for m in memberships if m in BROAD_INDEX_CODES]
        parent = next((b for b in BROAD_PRIORITY if b in broad_members), None)
        if parent is not None:
            return {
                "benchmark_type": BenchmarkType.PARENT_INDEX_PROXY.value,
                "benchmark_code": parent,
                "is_proxy": True,
                "peer_security_ids": [],
                "peer_symbols": [],
                "peer_count": 0,
                "alternative_benchmarks": [m for m in memberships if m != parent],
                "resolution_reason": f"PARENT_INDEX_PROXY:{parent}:INSUFFICIENT_INDUSTRY_PEERS({ind_key or 'UNCLASSIFIED'})",
                "industry_key": ind_key,
            }

    # Tier 4: Unresolved
    return {
        "benchmark_type": BenchmarkType.NONE.value,
        "benchmark_code": None,
        "is_proxy": False,
        "peer_security_ids": [],
        "peer_symbols": [],
        "peer_count": 0,
        "alternative_benchmarks": memberships,
        "resolution_reason": "BENCHMARK_UNRESOLVED:NO_SECTOR_PEERS_OR_PARENT",
        "industry_key": ind_key,
    }


def compute_compounded_peer_basket_returns(
    *,
    peer_bars_by_id: dict[str, list[dict[str, Any]]],
    trading_dates: list[date],
    min_valid_peers: int = 3,
    horizons: tuple[int, ...] = (1, 3, 5, 10, 20),
    subject_security_id: str | None = None,
) -> dict[str, Any]:
    """Compute equal-weighted daily peer returns compounded across requested horizons.

    Strictly:
    - Excludes `subject_security_id` defensively even if caller accidentally passed it.
    - For each trading session `d` in the needed window, computes each peer's 1-session return
      using `close[d] / close[prev_d] - 1`.
    - Requires >= `min_valid_peers` valid peers on EVERY single session in horizon `k`.
      If any session in the horizon has < `min_valid_peers`, that horizon is marked `INSUFFICIENT_HISTORY`
      / `SOURCE_MISSING` rather than silently shrinking the cohort or forward-filling!
    - Compounds daily equal-weighted basket returns: `prod(1 + r_day) - 1`.
    """
    if not trading_dates or len(trading_dates) < 2:
        return {
            "returns": {f"{k}d": {"value": None, "status": FeatureStatus.INSUFFICIENT_HISTORY.value} for k in horizons},
            "daily_peer_counts": {},
            "min_peer_count_5d": 0,
            "valid_member_count": 0,
            "basket_index_level": None,
            "basket_index_level_5d_ago": None,
        }

    # Build O(1) close map per peer excluding subject
    peer_close_by_date: dict[str, dict[date, float]] = {}
    for pid, bars in peer_bars_by_id.items():
        if subject_security_id is not None and pid == subject_security_id:
            continue
        peer_close_by_date[pid] = {b["trade_date"]: float(b["close"]) for b in bars if float(b["close"]) > 0}

    max_h = max(horizons)
    needed_dates = trading_dates[-(max_h + 1) :]
    daily_basket_ret: list[tuple[date, float | None, int]] = []

    for i in range(1, len(needed_dates)):
        prev_d = needed_dates[i - 1]
        cur_d = needed_dates[i]
        rets_today: list[float] = []
        for cmap in peer_close_by_date.values():
            c_prev = cmap.get(prev_d)
            c_cur = cmap.get(cur_d)
            if c_prev and c_cur and c_prev > 0:
                rets_today.append((c_cur / c_prev) - 1.0)
        if len(rets_today) >= min_valid_peers:
            ew = sum(rets_today) / float(len(rets_today))
            daily_basket_ret.append((cur_d, ew, len(rets_today)))
        else:
            daily_basket_ret.append((cur_d, None, len(rets_today)))

    returns_out: dict[str, dict[str, Any]] = {}
    for k in horizons:
        key = f"{k}d"
        if len(daily_basket_ret) < k:
            returns_out[key] = {
                "value": None,
                "status": FeatureStatus.INSUFFICIENT_HISTORY.value,
                "reason": f"Fewer than {k} completed trading sessions available for peer basket.",
            }
            continue
        window = daily_basket_ret[-k:]
        if any(r is None for _, r, _ in window):
            min_cnt = min(c for _, _, c in window)
            returns_out[key] = {
                "value": None,
                "status": FeatureStatus.SOURCE_MISSING.value,
                "reason": f"Peer count fell below minimum {min_valid_peers} (min={min_cnt}) during {k}D window.",
            }
            continue
        comp = 1.0
        for _, r, _ in window:
            comp *= (1.0 + float(r))
        returns_out[key] = {
            "value": round(comp - 1.0, 8),
            "status": FeatureStatus.AVAILABLE.value,
            "min_peers_in_window": min(c for _, _, c in window),
        }

    # Build synthetic basket level (base 100 at start of window) for RS ratio change
    level_series: list[float | None] = [100.0]
    for _, r, _ in daily_basket_ret:
        if r is None or level_series[-1] is None:
            level_series.append(None)
        else:
            level_series.append(level_series[-1] * (1.0 + r))

    latest_count = daily_basket_ret[-1][2] if daily_basket_ret else 0
    min_5d_cnt = min((c for _, _, c in daily_basket_ret[-5:]), default=0) if len(daily_basket_ret) >= 5 else latest_count

    return {
        "returns": returns_out,
        "daily_peer_counts": {d.isoformat(): c for d, _, c in daily_basket_ret[-5:]},
        "min_peer_count_5d": min_5d_cnt,
        "valid_member_count": latest_count,
        "basket_index_level": round(level_series[-1], 6) if level_series[-1] is not None else None,
        "basket_index_level_5d_ago": (
            round(level_series[-6], 6) if len(level_series) >= 6 and level_series[-6] is not None else None
        ),
    }
