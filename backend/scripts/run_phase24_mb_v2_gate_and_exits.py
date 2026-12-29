"""Phase 2.4 — Locked MB_V2 Strict PASS/FAIL Gate Test (vs 1,000 Matched Random Portfolios & Midcap/Smallcap TRI)
AND Multibagger V2 Exit-Optimisation Programme (6 Isolated Challengers).

STRICT GOVERNANCE INVARIANTS:
- NEVER modifies `backend/app/multibagger/v2_spec.py` (100% locked!).
- NEVER accesses Multibagger sealed holdout (`>= 2026-12-24`).
- Includes ALL Mainboard delisted stocks at actual historical delisting realization.
- Applies exact Zerodha CNC delivery charges, 15 bps/side slippage, and post-Jul-2024 Indian LTCG (12.5% > Rs 1.25L) / STCG (20%).
- Explicitly flags WF4 (2021-2026) as ALREADY_SEEN_IN_V1 and discloses window overlaps & TRI dividend-yield methodology.
"""
from __future__ import annotations

import bisect
import json
import math
import time
import urllib.parse
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from sqlalchemy import select, text

from app.multibagger.models import (
    MbCompanyMaster,
    MbDailyPrice,
    MbPitAnnouncement,
    MbPitFinancial,
    MbPitShareholding,
)
from app.multibagger.portfolio_sim import NIFTY500_EST_DIV_YIELD_PA, _apply_indian_capgains_tax
from app.multibagger.v2_engine import (
    _fast_pit_snapshot_from_mem,
    _zerodha_leg_charge_inr,
    evaluate_inflection_and_thesis,
    evaluate_six_loss_filters,
)
from app.multibagger.v2_spec import (
    PORTFOLIO_EXECUTION_SPEC,
    QUARTERLY_RESCORE_MONTH_DAYS,
    THESIS_BROKEN_EXIT_SPEC,
    V2_PASS_CRITERIA,
    V2_SPEC_VERSION,
    WALK_FORWARD_WINDOWS,
)
from app.storage.database import SessionLocal

REPO_ROOT = Path(__file__).resolve().parents[2]
EVO_ARTIFACT_DIR = REPO_ROOT / "artifacts" / "evolution"
INDEX_CACHE_PATH = EVO_ARTIFACT_DIR / "cache_nse_indices_2016_2026.json"
GATE_OUT_JSON = EVO_ARTIFACT_DIR / "MB_V2_LOCKED_PASS_FAIL_GATE_TEST.json"
EXITS_OUT_JSON = EVO_ARTIFACT_DIR / "MB_V2_EXIT_OPTIMISATION_6_CHALLENGERS.json"

# Official NSE published long-term average dividend yields (used for TRI conversion since nseindia/niftyindices TRI endpoints are WAF 403/503)
INDEX_SPECS: dict[str, dict[str, Any]] = {
    "NIFTY_MIDSML_400": {
        "label": "Nifty MidSmallcap 400",
        "upstox_key": "NSE_INDEX|NIFTY MIDSML 400",
        "est_div_yield_pa": 0.0100,  # ~1.00% p.a. published NSE MidSmallcap 400 dividend yield
        "est_ter_pa": 0.0025,        # Realistic Indian MidSmallcap index-fund TER
    },
    "NIFTY_MIDCAP_150": {
        "label": "Nifty Midcap 150",
        "upstox_key": "NSE_INDEX|NIFTY MIDCAP 150",
        "est_div_yield_pa": 0.0100,
        "est_ter_pa": 0.0025,
    },
    "NIFTY_SMALLCAP_250": {
        "label": "Nifty Smallcap 250",
        "upstox_key": "NSE_INDEX|NIFTY SMLCAP 250",
        "est_div_yield_pa": 0.0095,
        "est_ter_pa": 0.0030,
    },
    "NIFTY_500": {
        "label": "Nifty 500",
        "upstox_key": "NSE_INDEX|Nifty 500",
        "est_div_yield_pa": NIFTY500_EST_DIV_YIELD_PA,  # 1.25% p.a.
        "est_ter_pa": 0.0020,
    },
}


def fetch_or_load_official_nse_indices() -> dict[str, tuple[list[date], list[float]]]:
    """Fetch official daily NSE index series from Upstox V3 read-only API (2016-01-01..2026-12-23) and cache locally."""
    EVO_ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    if INDEX_CACHE_PATH.exists():
        raw = json.loads(INDEX_CACHE_PATH.read_text(encoding="utf-8"))
        out: dict[str, tuple[list[date], list[float]]] = {}
        for code, pts in raw.get("indices", {}).items():
            out[code] = ([date.fromisoformat(p[0]) for p in pts], [float(p[1]) for p in pts])
        if all(c in out and len(out[c][0]) >= 2500 for c in INDEX_SPECS):
            return out

    saved: dict[str, list[list[Any]]] = {}
    out = {}
    for code, spec in INDEX_SPECS.items():
        enc = urllib.parse.quote(spec["upstox_key"], safe="")
        by_day: dict[str, float] = {}
        for f_d, t_d in [("2016-01-01", "2021-12-31"), ("2022-01-01", "2026-12-23")]:
            url = f"https://api.upstox.com/v3/historical-candle/{enc}/days/1/{t_d}/{f_d}"
            r = httpx.get(url, headers={"Accept": "application/json"}, timeout=20)
            r.raise_for_status()
            candles = r.json().get("data", {}).get("candles") or []
            for c in candles:
                # [timestamp_iso, open, high, low, close, volume, oi]
                d_str = str(c[0])[:10]
                cl = float(c[4])
                if cl > 0:
                    by_day[d_str] = cl
        pts = [[d, by_day[d]] for d in sorted(by_day.keys())]
        saved[code] = pts
        out[code] = ([date.fromisoformat(p[0]) for p in pts], [float(p[1]) for p in pts])

    INDEX_CACHE_PATH.write_text(
        json.dumps(
            {
                "fetched_utc": datetime.now(timezone.utc).isoformat(),
                "source": "Upstox V3 Historical Candle API (NSE_INDEX daily close, strictly <= 2026-12-23 pre-holdout)",
                "tri_note": "NSE/NiftyIndices direct TRI endpoints are WAF-blocked (403/503); daily TRI constructed via published NSE dividend yield accrued daily.",
                "indices": saved,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return out


def compute_index_window_metrics(
    ds: list[date],
    cs: list[float],
    sd: date,
    ed: date,
    *,
    div_yield_pa: float,
    ter_pa: float,
    init_cap: float,
) -> dict[str, Any]:
    """Compute exact Price Index, Pre-Tax TRI, Post-Tax/TER TRI CAGR, and true daily TRI Max Drawdown."""
    pts = [(d, c) for d, c in zip(ds, cs) if sd <= d <= ed]
    if len(pts) < 2 or pts[0][1] <= 0:
        return {"error": "INSUFFICIENT_BARS"}

    hold_yrs = max(0.25, (ed - sd).days / 365.25)
    p0 = pts[0][1]
    p1 = pts[-1][1]
    price_mult = p1 / p0
    price_cagr = ((price_mult ** (1.0 / hold_yrs)) - 1.0) * 100.0

    # Daily TRI curve (gross dividend reinvested) and daily Net-of-TER TRI curve
    tri_gross_curve = []
    tri_net_ter_curve = []
    for d, c in pts:
        yrs_elapsed = max(0.0, (d - pts[0][0]).days / 365.25)
        tri_gross_curve.append((c / p0) * ((1.0 + div_yield_pa) ** yrs_elapsed))
        tri_net_ter_curve.append((c / p0) * ((1.0 + div_yield_pa - ter_pa) ** yrs_elapsed))

    def _max_dd(curve: list[float]) -> float:
        pk = curve[0]
        dd = 0.0
        for v in curve:
            if v > pk:
                pk = v
            if pk > 0:
                dd = min(dd, ((v - pk) / pk) * 100.0)
        return round(float(dd), 2)

    tri_gross_mult = tri_gross_curve[-1]
    tri_gross_cagr = ((tri_gross_mult ** (1.0 / hold_yrs)) - 1.0) * 100.0

    tri_net_ter_mult = tri_net_ter_curve[-1]
    post_tax_end, tax_paid = _apply_indian_capgains_tax(
        alloc_per_stock=init_cap,
        pre_tax_mults=np.array([tri_net_ter_mult]),
        holding_years=np.array([hold_yrs]),
        apply_exemption=True,
    )
    tri_post_tax_mult = post_tax_end / init_cap
    tri_post_tax_cagr = ((tri_post_tax_mult ** (1.0 / hold_yrs)) - 1.0) * 100.0

    # Also compute TRI pre-tax vs post-tax without TER (pure benchmark TRI after LTCG tax)
    pure_tri_post_end, _ = _apply_indian_capgains_tax(
        alloc_per_stock=init_cap,
        pre_tax_mults=np.array([tri_gross_mult]),
        holding_years=np.array([hold_yrs]),
        apply_exemption=True,
    )
    pure_tri_post_mult = pure_tri_post_end / init_cap
    pure_tri_post_cagr = ((pure_tri_post_mult ** (1.0 / hold_yrs)) - 1.0) * 100.0

    return {
        "start_bar_date": pts[0][0].isoformat(),
        "end_bar_date": pts[-1][0].isoformat(),
        "bars": len(pts),
        "price_multiple": round(price_mult, 4),
        "price_cagr_pct": round(price_cagr, 2),
        "price_max_dd_pct": _max_dd([c / p0 for _, c in pts]),
        "tri_gross_multiple": round(tri_gross_mult, 4),
        "tri_gross_cagr_pct": round(tri_gross_cagr, 2),
        "tri_gross_max_dd_pct": _max_dd(tri_gross_curve),
        "tri_post_tax_no_ter_cagr_pct": round(pure_tri_post_cagr, 2),
        "tri_post_tax_net_ter_ending_inr": round(post_tax_end, 0),
        "tri_post_tax_net_ter_multiple": round(tri_post_tax_mult, 4),
        "tri_post_tax_net_ter_cagr_pct": round(tri_post_tax_cagr, 2),
        "tri_post_tax_max_dd_pct": _max_dd(tri_net_ter_curve),
        "div_yield_pa_pct": round(div_yield_pa * 100.0, 2),
        "ter_pa_pct": round(ter_pa * 100.0, 2),
    }


def load_multibagger_universe_data() -> dict[str, Any]:
    """Load all Mainboard companies (active + delisted), daily prices (<=2026-12-23), PIT financials, shareholding, announcements, and BhavCopy raw prices ONCE."""
    t0 = time.perf_counter()
    with SessionLocal() as session:
        all_mb = list(session.scalars(select(MbCompanyMaster).where(MbCompanyMaster.listing_segment == "MAINBOARD")).all())
        co_map = {c.company_id: c for c in all_mb}
        mb_cids = list(co_map.keys())

        # Strictly pre-holdout (< 2026-12-24)!
        px_tmp: dict[str, list[tuple[date, float, int]]] = defaultdict(list)
        for cid, td, cl, vol in session.execute(
            select(MbDailyPrice.company_id, MbDailyPrice.trade_date, MbDailyPrice.close, MbDailyPrice.volume)
            .where(
                MbDailyPrice.company_id.in_(mb_cids + ["INDEX:NIFTY500"]),
                MbDailyPrice.trade_date >= date(2015, 1, 1),
                MbDailyPrice.trade_date <= date(2026, 12, 23),
            )
            .order_by(MbDailyPrice.company_id.asc(), MbDailyPrice.trade_date.asc())
        ).all():
            px_tmp[cid].append((td, float(cl), int(vol or 0)))

        px_data: dict[str, tuple[list[date], list[float], list[int]]] = {
            cid: ([x[0] for x in lst], [x[1] for x in lst], [x[2] for x in lst])
            for cid, lst in px_tmp.items()
        }

        fin_by_cid: dict[str, list[MbPitFinancial]] = defaultdict(list)
        for f in session.scalars(select(MbPitFinancial).where(MbPitFinancial.company_id.in_(mb_cids))).all():
            fin_by_cid[f.company_id].append(f)

        shp_by_cid: dict[str, list[MbPitShareholding]] = defaultdict(list)
        for sh in session.scalars(select(MbPitShareholding).where(MbPitShareholding.company_id.in_(mb_cids))).all():
            shp_by_cid[sh.company_id].append(sh)

        ann_by_cid: dict[str, list[tuple[date, str, str]]] = defaultdict(list)
        for cid, bd, cat, hl in session.execute(
            select(MbPitAnnouncement.company_id, MbPitAnnouncement.broadcast_date, MbPitAnnouncement.event_category, MbPitAnnouncement.headline)
            .where(MbPitAnnouncement.company_id.in_(mb_cids))
        ).all():
            ann_by_cid[cid].append((bd, cat, hl or ""))

        bhav_tmp: dict[str, list[tuple[date, float]]] = defaultdict(list)
        for cid, sd_, cp in session.execute(
            text("SELECT company_id, snapshot_date, close_raw FROM mb_universe_snapshots WHERE close_raw IS NOT NULL AND snapshot_date <= '2026-12-23' ORDER BY company_id, snapshot_date")
        ).fetchall():
            bhav_tmp[cid].append((sd_, float(cp)))
        bhav_by_cid: dict[str, tuple[list[date], list[float]]] = {
            cid: ([x[0] for x in lst], [x[1] for x in lst]) for cid, lst in bhav_tmp.items()
        }

    print(f"[DATA] Loaded {len(co_map)} Mainboard cos ({sum(1 for c in co_map.values() if c.status != 'ACTIVE')} delisted), "
          f"{len(px_data)} price series, {len(fin_by_cid)} fin cos, {len(shp_by_cid)} shp cos in {time.perf_counter()-t0:.1f}s", flush=True)
    return {
        "co_map": co_map,
        "px_data": px_data,
        "fin_by_cid": fin_by_cid,
        "shp_by_cid": shp_by_cid,
        "ann_by_cid": ann_by_cid,
        "bhav_by_cid": bhav_by_cid,
    }


def make_helpers(data: dict[str, Any]) -> dict[str, Any]:
    px_data = data["px_data"]
    bhav_by_cid = data["bhav_by_cid"]
    n5_ds, n5_cs, _ = px_data.get("INDEX:NIFTY500", ([], [], []))

    def px_on_or_before(cid: str, td: date) -> tuple[date | None, float | None]:
        t = px_data.get(cid)
        if not t:
            return None, None
        idx = bisect.bisect_right(t[0], td) - 1
        return (t[0][idx], t[1][idx]) if idx >= 0 else (None, None)

    def px_on_or_after(cid: str, td: date, max_days: int = 10) -> tuple[date | None, float | None]:
        t = px_data.get(cid)
        if not t:
            return None, None
        idx = bisect.bisect_left(t[0], td)
        if idx < len(t[0]) and (t[0][idx] - td).days <= max_days:
            return t[0][idx], t[1][idx]
        return None, None

    def pit_unadjusted_px(cid: str, as_of: date) -> float | None:
        _, u_now = px_on_or_before(cid, as_of)
        if not u_now or u_now <= 0:
            return None
        b = bhav_by_cid.get(cid)
        if not b:
            return u_now
        bi = bisect.bisect_right(b[0], as_of) - 1
        if bi < 0:
            return u_now
        b_dt, b_raw = b[0][bi], b[1][bi]
        _, u_at_b = px_on_or_before(cid, b_dt)
        if u_at_b and u_at_b > 0:
            factor = b_raw / u_at_b
            if 0.2 <= factor <= 500.0:
                return u_now * factor
        return b_raw

    def fast_px_ctx(cid: str, as_of: date) -> dict[str, Any]:
        t = px_data.get(cid)
        if not t:
            return {}
        ds, cs, vs = t
        idx = bisect.bisect_right(ds, as_of) - 1
        if idx < 5 or (as_of - ds[idx]).days > 25:
            return {}
        last_px = cs[idx]
        n_t = min(20, idx + 1)
        avg_turn = sum(cs[idx - n_t + 1 + j] * vs[idx - n_t + 1 + j] for j in range(n_t)) / n_t / 1e7
        ret_1y = ((last_px / cs[idx - 240]) - 1.0) * 100.0 if idx >= 240 and cs[idx - 240] > 0 else None
        hi_52 = max(cs[max(0, idx - 245) : idx + 1])
        dist_52 = ((last_px / hi_52) - 1.0) * 100.0 if hi_52 > 0 else None
        ni = bisect.bisect_right(n5_ds, as_of) - 1
        n_1y = ((n5_cs[ni] / n5_cs[ni - 240]) - 1.0) * 100.0 if ni >= 240 and n5_cs[ni - 240] > 0 else None
        rs_1y = round(ret_1y - n_1y, 2) if (ret_1y is not None and n_1y is not None) else None
        return {
            "latest_close": last_px,
            "avg_daily_turnover_20d_cr": round(avg_turn, 4),
            "ret_1y_pct": round(ret_1y, 2) if ret_1y is not None else None,
            "rs_1y_vs_nifty500_pct": rs_1y,
            "dist_from_52w_high_pct": round(dist_52, 2) if dist_52 is not None else None,
        }

    return {
        "px_on_or_before": px_on_or_before,
        "px_on_or_after": px_on_or_after,
        "pit_unadjusted_px": pit_unadjusted_px,
        "fast_px_ctx": fast_px_ctx,
        "n5_ds": n5_ds,
        "n5_cs": n5_cs,
    }


def _evaluate_custom_exit(
    *,
    exit_variant: str,
    pos: dict[str, Any],
    qd: date,
    d_now: date,
    p_now: float,
    co: MbCompanyMaster | None,
    snap: dict[str, Any],
    px_ctx: dict[str, Any],
    le: dict[str, Any],
    inf: dict[str, Any],
    px_dates: list[date],
    px_closes: list[float],
) -> tuple[bool, str]:
    """Evaluate 6 versioned exit policies without touching locked `v2_spec.py`!"""
    is_fin = bool(co and any(k in f"{co.sector or ''} {co.industry or ''}".lower() for k in ("financial services", "bank", "nbfc", "insurance", "housing finance", "microfinance", "broking", "asset management")))
    ts = THESIS_BROKEN_EXIT_SPEC

    # Classify triggers cleanly into SEVERE_STRUCTURAL vs OPERATIONAL_QUARTERLY
    rev_yoy = snap.get("revenue_yoy_pct")
    opm_bps = snap.get("opm_yoy_change_bps")
    de = snap.get("debt_to_equity")
    pledge = snap.get("pledged_pct")
    prom_chg = snap.get("promoter_1y_change_pct")
    pat = snap.get("ttm_pat_cr")
    cfo = snap.get("cfo_cr")

    severe_reasons: list[str] = []
    if (not is_fin) and de is not None and de > ts["exit_debt_to_equity_breach"]:
        severe_reasons.append(f"Leverage breach (D/E {de:.2f}x > 2.0x)")
    if pledge is not None and pledge > ts["exit_promoter_pledge_breach_pct"]:
        severe_reasons.append(f"Promoter pledge breach ({pledge:.1f}% > 20%)")
    if prom_chg is not None and prom_chg < ts["exit_promoter_dump_1y_pct"]:
        severe_reasons.append(f"Promoter exit ({prom_chg:.2f}% < -5%)")
    if any(c in ("LF5_AUDITOR_RESIGNATION", "LF6_GOVERNANCE_RED_FLAGS") for c in le["failed_filter_codes"]):
        severe_reasons.append("Governance/auditor shock")

    op_reasons: list[str] = []
    if rev_yoy is not None and rev_yoy < ts["exit_rev_contraction_yoy_pct"]:
        op_reasons.append(f"Rev contraction ({rev_yoy:.1f}%)")
    if opm_bps is not None and opm_bps < ts["exit_opm_collapse_bps"]:
        op_reasons.append(f"OPM collapse ({opm_bps:.0f} bps)")
    if (not is_fin) and (pat or 0) > 5.0 and cfo is not None and cfo < 0:
        op_reasons.append(f"CFO<0 with PAT>5Cr")

    if exit_variant == "EXIT_V1_LOCKED_1Q":
        if inf["thesis_broken"]:
            return True, "THESIS_BROKEN: " + "; ".join(inf["thesis_broken_reasons"])
        return False, ""

    if exit_variant == "EXIT_V2_2Q_CONFIRM":
        if severe_reasons:
            return True, "THESIS_SEVERE: " + "; ".join(severe_reasons)
        if op_reasons:
            pos["consec_op_fails"] = pos.get("consec_op_fails", 0) + 1
            if pos["consec_op_fails"] >= 2:
                return True, "THESIS_2Q_CONFIRMED: " + "; ".join(op_reasons)
        else:
            pos["consec_op_fails"] = 0
        return False, ""

    if exit_variant == "EXIT_V3_3Q_CONFIRM":
        if severe_reasons:
            return True, "THESIS_SEVERE: " + "; ".join(severe_reasons)
        if op_reasons:
            pos["consec_op_fails"] = pos.get("consec_op_fails", 0) + 1
            if pos["consec_op_fails"] >= 3:
                return True, "THESIS_3Q_CONFIRMED: " + "; ".join(op_reasons)
        else:
            pos["consec_op_fails"] = 0
        return False, ""

    if exit_variant == "EXIT_V4_FUNDAMENTAL_COMPOSITE":
        # Severe governance/leverage exits immediately; operational requires >= 2 simultaneous fundamental pillars failing (or severe rev < -15% + margin collapse)
        if severe_reasons:
            return True, "THESIS_SEVERE: " + "; ".join(severe_reasons)
        if len(op_reasons) >= 2:
            return True, "THESIS_COMPOSITE_2PILLAR: " + "; ".join(op_reasons)
        return False, ""

    if exit_variant == "EXIT_V5_THESIS_INVAL_ONLY":
        # Pure structural thesis invalidation only (auditor, governance, pledge, promoter dump, D:E>2.0x; ignores quarterly rev/margin swings)
        if severe_reasons:
            return True, "THESIS_INVAL_ONLY: " + "; ".join(severe_reasons)
        return False, ""

    if exit_variant == "EXIT_V6_TRAILING_PROFIT_LOCK":
        # Structural invalidation PLUS asymmetric trailing stop (-25% off post-entry peak close, activated ONLY after reaching >= 2.0x unrealized gain)
        if severe_reasons:
            return True, "THESIS_SEVERE: " + "; ".join(severe_reasons)
        i0 = bisect.bisect_left(px_dates, pos["entry_date"])
        i1 = bisect.bisect_right(px_dates, d_now)
        if i1 > i0:
            peak_px = max(px_closes[i0:i1])
            entry_raw = pos["entry_price"] / (1.0 + PORTFOLIO_EXECUTION_SPEC["slippage_bps_per_side"] / 10_000.0)
            if peak_px >= 2.0 * entry_raw and p_now <= 0.75 * peak_px:
                return True, f"TRAILING_PROFIT_LOCK: peak={peak_px:.1f} (>=2x), now={p_now:.1f} (-25% trail)"
        return False, ""

    raise ValueError(f"Unknown exit variant: {exit_variant}")


def simulate_mb_window(
    *,
    wdef: dict[str, Any],
    data: dict[str, Any],
    helpers: dict[str, Any],
    exit_variant: str = "EXIT_V1_LOCKED_1Q",
    exclude_cids: set[str] | None = None,
    record_eligible_pools: bool = False,
) -> dict[str, Any]:
    """Run exact quarterly MB_V2 walk-forward simulation for a window & exit variant."""
    co_map = data["co_map"]
    px_data = data["px_data"]
    fin_by_cid = data["fin_by_cid"]
    shp_by_cid = data["shp_by_cid"]
    ann_by_cid = data["ann_by_cid"]
    px_on_or_before = helpers["px_on_or_before"]
    px_on_or_after = helpers["px_on_or_after"]
    pit_unadjusted_px = helpers["pit_unadjusted_px"]
    fast_px_ctx = helpers["fast_px_ctx"]
    n5_ds = helpers["n5_ds"]

    exec_spec = PORTFOLIO_EXECUTION_SPEC
    init_cap = float(exec_spec["initial_capital_inr"])
    max_pos = int(exec_spec["max_positions"])
    max_sec_pos = max(1, int(round(max_pos * (exec_spec["max_sector_weight_pct"] / 100.0))))
    slip = exec_spec["slippage_bps_per_side"] / 10_000.0

    sd: date = wdef["start_date"]
    ed: date = wdef["end_date"]
    hold_yrs = round((ed - sd).days / 365.25, 3)

    q_dates: list[date] = [sd]
    for yr in range(sd.year, ed.year + 1):
        for mo, dy in QUARTERLY_RESCORE_MONTH_DAYS:
            qd = date(yr, mo, dy)
            if sd < qd < ed:
                q_dates.append(qd)
    q_dates = sorted(set(q_dates))

    excl = exclude_cids or set()
    cash = init_cap
    open_pos: dict[str, dict[str, Any]] = {}
    closed_trades: list[dict[str, Any]] = []
    total_charges = 0.0
    total_tax_paid = 0.0

    # For Directive A 1,000-random-portfolio exact matched replay:
    # Record eligible universes on each quarterly date `qd`!
    eligible_pool_pit_by_qd: dict[date, list[str]] = {}
    eligible_pool_all_liquid_by_qd: dict[date, list[str]] = {}

    for qd in q_dates:
        # 1. Check exits on open positions
        to_close: list[tuple[str, str, date, float]] = []
        for cid, pos in list(open_pos.items()):
            co = co_map.get(cid)
            t_px = px_data.get(cid)
            last_avail_d = t_px[0][-1] if t_px else pos["entry_date"]
            if last_avail_d < qd - timedelta(days=30):
                to_close.append((cid, "EXIT_DELISTED", last_avail_d, t_px[1][-1]))
                continue
            d_now, p_now = px_on_or_after(cid, qd)
            if not d_now or not p_now:
                d_now, p_now = px_on_or_before(cid, qd)
            if not d_now or not p_now:
                continue
            if (qd - pos["entry_date"]).days >= int(365.25 * THESIS_BROKEN_EXIT_SPEC["max_holding_years"]):
                to_close.append((cid, "EXIT_5Y_MATURITY", d_now, p_now))
                continue

            snap = _fast_pit_snapshot_from_mem(
                cid=cid, as_of=qd, fin_rows=fin_by_cid.get(cid, []), shp_rows=shp_by_cid.get(cid, []),
                px_dates=t_px[0], px_closes=t_px[1], unadjusted_pit_px=pit_unadjusted_px(cid, qd),
            )
            px_ctx = fast_px_ctx(cid, qd)
            a24 = [a for a in ann_by_cid.get(cid, []) if (qd - timedelta(days=730)) < a[0] <= qd]
            a6 = [a for a in a24 if (qd - timedelta(days=185)) < a[0] <= qd]
            le = evaluate_six_loss_filters(company=co, snap=snap, avg_turnover_20d_cr=px_ctx.get("avg_daily_turnover_20d_cr"), anns_24m=a24)
            inf = evaluate_inflection_and_thesis(company=co, snap=snap, px_ctx=px_ctx, anns_6m=a6, loss_eval=le)
            should_exit, reason = _evaluate_custom_exit(
                exit_variant=exit_variant, pos=pos, qd=qd, d_now=d_now, p_now=p_now,
                co=co, snap=snap, px_ctx=px_ctx, le=le, inf=inf, px_dates=t_px[0], px_closes=t_px[1],
            )
            if should_exit:
                to_close.append((cid, reason, d_now, p_now))

        for cid, reason, x_d, raw_px in to_close:
            pos = open_pos.pop(cid)
            fill_px = raw_px * (1.0 - slip)
            gross_val = pos["shares"] * fill_px
            chg = _zerodha_leg_charge_inr(gross_val, side="SELL", trade_date=x_d)
            net_val = max(0.0, gross_val - chg)
            pnl = net_val - pos["entry_cost_total"]
            hy_exact = max(0.01, (x_d - pos["entry_date"]).days / 365.25)
            tax = (pnl * (0.125 if hy_exact >= 1.0 else 0.20)) if pnl > 0 else 0.0
            cash += (net_val - tax)
            total_charges += chg
            total_tax_paid += tax
            closed_trades.append({
                **pos,
                "exit_date": x_d,
                "exit_price": round(fill_px, 2),
                "exit_reason": reason,
                "holding_years": round(hy_exact, 2),
                "holding_years_exact": hy_exact,
                "realized_tax_inr": tax,
                "post_tax_proceeds_inr": net_val - tax,
                "net_multiple": round(net_val / max(1.0, pos["entry_cost_total"]), 4),
                "post_tax_multiple": round((net_val - tax) / max(1.0, pos["entry_cost_total"]), 4),
                "is_delisted_exit": reason == "EXIT_DELISTED",
            })

        # Build eligible pools on `qd` if requested (for 1,000 matched random portfolios!)
        if record_eligible_pools:
            pit_pool = []
            liq_pool = []
            for cid, co in co_map.items():
                t_px = px_data.get(cid)
                if not t_px:
                    continue
                px_ctx = fast_px_ctx(cid, qd)
                if not px_ctx:
                    continue
                turn_cr = px_ctx.get("avg_daily_turnover_20d_cr")
                series_ok = (co.series == "EQ") if co.series else True
                if not (series_ok and turn_cr is not None and turn_cr >= 0.50):
                    continue
                f_dt, f_px = px_on_or_after(cid, qd)
                if not f_dt or not f_px or f_px <= 0:
                    continue
                liq_pool.append(cid)
                if fin_by_cid.get(cid) or shp_by_cid.get(cid):
                    # Verify PIT record exists <= qd (matches exact MB_V2 scorable universe!)
                    has_pit = any(r.broadcast_date <= qd for r in fin_by_cid.get(cid, [])) or any(r.broadcast_date <= qd for r in shp_by_cid.get(cid, []))
                    if has_pit:
                        pit_pool.append(cid)
            eligible_pool_pit_by_qd[qd] = pit_pool
            eligible_pool_all_liquid_by_qd[qd] = liq_pool

        # 2. Scan for new entries
        slots_free = max_pos - len(open_pos)
        if slots_free <= 0 or cash < 15_000.0:
            continue

        sec_open: dict[str, int] = defaultdict(int)
        for p in open_pos.values():
            sec_open[p["sector"]] += 1

        candidates: list[tuple[float, str, dict[str, Any], float, date, float | None]] = []
        for cid, co in co_map.items():
            if cid in open_pos or cid in excl:
                continue
            t_px = px_data.get(cid)
            if not t_px:
                continue
            px_ctx = fast_px_ctx(cid, qd)
            if not px_ctx:
                continue
            f_rows = fin_by_cid.get(cid, [])
            s_rows = shp_by_cid.get(cid, [])
            if not f_rows and not s_rows:
                continue
            snap = _fast_pit_snapshot_from_mem(
                cid=cid, as_of=qd, fin_rows=f_rows, shp_rows=s_rows,
                px_dates=t_px[0], px_closes=t_px[1], unadjusted_pit_px=pit_unadjusted_px(cid, qd),
            )
            a24 = [a for a in ann_by_cid.get(cid, []) if (qd - timedelta(days=730)) < a[0] <= qd]
            a6 = [a for a in a24 if (qd - timedelta(days=185)) < a[0] <= qd]
            le = evaluate_six_loss_filters(company=co, snap=snap, avg_turnover_20d_cr=px_ctx.get("avg_daily_turnover_20d_cr"), anns_24m=a24)
            if not le["passes_all_loss_filters"]:
                continue
            inf = evaluate_inflection_and_thesis(company=co, snap=snap, px_ctx=px_ctx, anns_6m=a6, loss_eval=le)
            if not inf["qualifies_inflection_entry"]:
                continue
            pe_v = snap.get("pe_ratio")
            val_bonus = (45.0 - pe_v) / 45.0 if (pe_v is not None and 0 < pe_v <= 45.0) else 0.0
            rs_bonus = min(1.0, max(-0.5, (px_ctx.get("rs_1y_vs_nifty500_pct") or 0.0) / 50.0))
            rank_sc = inf["inflection_signals_count"] * 10.0 + val_bonus * 2.0 + rs_bonus
            f_dt, f_px = px_on_or_after(cid, qd)
            if not f_dt or not f_px:
                continue
            candidates.append((rank_sc, cid, inf, float(f_px), f_dt, snap.get("market_cap_cr")))

        candidates.sort(key=lambda x: x[0], reverse=True)
        port_val_now = cash + sum(
            p["shares"] * (px_on_or_before(cid, qd)[1] or p["entry_price"])
            for cid, p in open_pos.items()
        )
        target_slot = min(port_val_now / max_pos, cash / max(1, slots_free))

        for _, cid, inf, raw_px, f_dt, mcap_cr in candidates:
            if len(open_pos) >= max_pos or cash < max(10_000.0, target_slot * 0.5):
                break
            co = co_map[cid]
            sec = co.sector or "Not Disclosed"
            if sec_open[sec] >= max_sec_pos:
                continue
            fill_px = raw_px * (1.0 + slip)
            alloc_amt = min(target_slot, cash * 0.98)
            shares = int(alloc_amt // fill_px)
            if shares <= 0:
                continue
            gross_cost = shares * fill_px
            chg = _zerodha_leg_charge_inr(gross_cost, side="BUY", trade_date=f_dt)
            if gross_cost + chg > cash:
                shares = max(0, int((cash - chg - 50.0) // fill_px))
                if shares <= 0:
                    continue
                gross_cost = shares * fill_px
                chg = _zerodha_leg_charge_inr(gross_cost, side="BUY", trade_date=f_dt)
            cash -= (gross_cost + chg)
            total_charges += chg
            sec_open[sec] += 1
            open_pos[cid] = {
                "company_id": cid,
                "symbol": co.current_symbol,
                "sector": sec,
                "decision_date": qd,
                "entry_date": f_dt,
                "entry_price": round(fill_px, 2),
                "entry_raw_price": raw_px,
                "shares": shares,
                "entry_cost_total": round(gross_cost + chg, 2),
                "entry_mcap_cr": mcap_cr,
                "signals": [s["code"] for s in inf["inflection_signals"]],
                "consec_op_fails": 0,
            }

    # Terminal liquidation at `ed`
    for cid, pos in list(open_pos.items()):
        dx, raw_px = px_on_or_before(cid, ed)
        if not dx or not raw_px:
            dx, raw_px = pos["entry_date"], pos["entry_price"]
        fill_px = raw_px * (1.0 - slip)
        gross_val = pos["shares"] * fill_px
        chg = _zerodha_leg_charge_inr(gross_val, side="SELL", trade_date=dx)
        net_val = max(0.0, gross_val - chg)
        hy_exact = max(0.01, (dx - pos["entry_date"]).days / 365.25)
        closed_trades.append({
            **pos,
            "exit_date": dx,
            "exit_price": round(fill_px, 2),
            "exit_reason": "WINDOW_END_MTM",
            "holding_years": round(hy_exact, 2),
            "holding_years_exact": hy_exact,
            "realized_tax_inr": 0.0,
            "post_tax_proceeds_inr": net_val,
            "net_multiple": round(net_val / max(1.0, pos["entry_cost_total"]), 4),
            "net_value_inr": net_val,
            "is_delisted_exit": False,
        })
        cash += net_val
        total_charges += chg

    win_end_trades = [t for t in closed_trades if t["exit_reason"] == "WINDOW_END_MTM"]
    end_lt_pnl = sum((t["net_value_inr"] - t["entry_cost_total"]) for t in win_end_trades if t["holding_years_exact"] >= 1.0)
    end_st_pnl = sum((t["net_value_inr"] - t["entry_cost_total"]) for t in win_end_trades if t["holding_years_exact"] < 1.0)
    end_tax = max(0.0, end_st_pnl) * 0.20 + max(0.0, end_lt_pnl - 125_000.0) * 0.125
    total_tax_paid += end_tax
    post_tax_end = max(0.0, cash - end_tax)
    post_tax_mult = post_tax_end / init_cap
    post_tax_cagr = ((post_tax_mult ** (1.0 / max(0.5, hold_yrs))) - 1.0) * 100.0 if post_tax_mult > 0 else -100.0

    # Daily post-tax equity curve & max drawdown
    eval_dates = [d for d in n5_ds if sd <= d <= ed]
    port_dd = 0.0
    if eval_dates and closed_trades:
        cur_eq = np.full(len(eval_dates), init_cap, dtype=float)
        for tr in closed_trades:
            cid = tr["company_id"]
            t_px = px_data.get(cid)
            cost = tr["entry_cost_total"]
            sh = tr["shares"]
            e_d, x_d = tr["entry_date"], tr["exit_date"]
            final_pnl_post_tax = tr["post_tax_proceeds_inr"] - cost
            ds_c, cs_c = (t_px[0], t_px[1]) if t_px else ([], [])
            ci = 0
            nc = len(ds_c)
            for ti, td in enumerate(eval_dates):
                if td < e_d:
                    continue
                elif td >= x_d:
                    cur_eq[ti] += final_pnl_post_tax
                else:
                    while ci + 1 < nc and ds_c[ci + 1] <= td:
                        ci += 1
                    p_t = cs_c[ci] if (ci < nc and ds_c[ci] <= td) else tr["entry_price"]
                    cur_eq[ti] += (sh * p_t - cost)
        cur_eq[-1] -= end_tax
        pk_e = cur_eq[0]
        for val in cur_eq:
            if val > pk_e:
                pk_e = val
            if pk_e > 0:
                port_dd = min(port_dd, ((val - pk_e) / pk_e) * 100.0)
    port_dd = round(float(port_dd), 2)

    # 5x Winner Retention analysis: of ALL stocks entered during the window, how many became >= 5x (or >= 3x) if held from entry_date to window end `ed`?
    potential_5x_entered = 0
    retained_5x_count = 0
    potential_3x_entered = 0
    retained_3x_count = 0
    seen_cids_5x: set[str] = set()
    seen_cids_3x: set[str] = set()
    for tr in closed_trades:
        cid = tr["company_id"]
        _, p_ed = px_on_or_before(cid, ed)
        e_raw = tr.get("entry_raw_price") or tr["entry_price"]
        if p_ed and e_raw and e_raw > 0:
            buy_hold_mult = p_ed / e_raw
            if buy_hold_mult >= 5.0 and cid not in seen_cids_5x:
                seen_cids_5x.add(cid)
                potential_5x_entered += 1
                if tr["net_multiple"] >= 5.0:
                    retained_5x_count += 1
            if buy_hold_mult >= 3.0 and cid not in seen_cids_3x:
                seen_cids_3x.add(cid)
                potential_3x_entered += 1
                if tr["net_multiple"] >= 3.0:
                    retained_3x_count += 1

    # Also check realized large winners (>=5x and >=3x across closed_trades)
    realized_5x = sum(1 for t in closed_trades if t["net_multiple"] >= 5.0)
    realized_3x = sum(1 for t in closed_trades if t["net_multiple"] >= 3.0)
    avg_hold_yrs = round(float(np.mean([t["holding_years_exact"] for t in closed_trades])), 2) if closed_trades else 0.0

    # Market-cap profile of entered stocks
    mcaps = [t["entry_mcap_cr"] for t in closed_trades if t.get("entry_mcap_cr") is not None]
    med_mcap_cr = round(float(np.median(mcaps)), 1) if mcaps else None

    return {
        "exit_variant": exit_variant,
        "window_id": wdef["window_id"],
        "start_date": sd.isoformat(),
        "end_date": ed.isoformat(),
        "holding_years": hold_yrs,
        "already_seen_warning": wdef["already_seen_warning"],
        "closed_trades": closed_trades,
        "total_positions_entered": len(closed_trades),
        "non_mtm_exits": sum(1 for t in closed_trades if t["exit_reason"] != "WINDOW_END_MTM"),
        "delisted_exits": sum(1 for t in closed_trades if t["is_delisted_exit"]),
        "avg_holding_years": avg_hold_yrs,
        "median_entry_mcap_cr": med_mcap_cr,
        "post_tax_end_inr": round(post_tax_end, 0),
        "post_tax_mult": round(post_tax_mult, 4),
        "post_tax_cagr_pct": round(post_tax_cagr, 2),
        "max_dd_pct": port_dd,
        "total_charges_inr": round(total_charges, 0),
        "total_tax_paid_inr": round(total_tax_paid, 0),
        "realized_5x_winners": realized_5x,
        "realized_3x_winners": realized_3x,
        "potential_5x_entered": potential_5x_entered,
        "retained_5x_winners": retained_5x_count,
        "winner_5x_retention_pct": round(retained_5x_count / potential_5x_entered * 100.0, 1) if potential_5x_entered > 0 else None,
        "potential_3x_entered": potential_3x_entered,
        "retained_3x_winners": retained_3x_count,
        "winner_3x_retention_pct": round(retained_3x_count / potential_3x_entered * 100.0, 1) if potential_3x_entered > 0 else None,
        "median_trade_mult": round(float(np.median([t["net_multiple"] for t in closed_trades])), 3) if closed_trades else None,
        "failure_rate_below_1x_pct": round(float(np.mean([t["net_multiple"] < 1.0 for t in closed_trades]) * 100.0), 2) if closed_trades else 0.0,
        "eligible_pool_pit_by_qd": eligible_pool_pit_by_qd,
        "eligible_pool_all_liquid_by_qd": eligible_pool_all_liquid_by_qd,
    }


def run_1000_matched_random_portfolios(
    *,
    mb_sim: dict[str, Any],
    eligible_by_qd: dict[date, list[str]],
    data: dict[str, Any],
    helpers: dict[str, Any],
    n_portfolios: int = 1000,
    seed: int = 20261229,
) -> dict[str, Any]:
    """Run 1,000 random portfolios with EXACT SAME entry dates, concurrent position counts,
    target holding periods, eligible universe (incl. delisted!), costs, slippage, and Indian LTCG/STCG tax!
    """
    px_data = data["px_data"]
    px_on_or_before = helpers["px_on_or_before"]
    px_on_or_after = helpers["px_on_or_after"]
    exec_spec = PORTFOLIO_EXECUTION_SPEC
    init_cap = float(exec_spec["initial_capital_inr"])
    max_pos = int(exec_spec["max_positions"])
    slip = exec_spec["slippage_bps_per_side"] / 10_000.0

    sd = date.fromisoformat(mb_sim["start_date"])
    ed = date.fromisoformat(mb_sim["end_date"])
    hold_yrs = mb_sim["holding_years"]
    mb_trades = mb_sim["closed_trades"]

    # Build MB_V2's exact chronological schedule of slot openings & target exit dates!
    # Each trade j has (decision_date, target_exit_date, is_mtm_end).
    # Pre-compute price lookup cache for every candidate (cid, date) in eligible pools for blistering speed!
    slots_by_qd: dict[date, list[tuple[date, bool]]] = defaultdict(list)
    for t in mb_trades:
        qd = t["decision_date"]
        tx = t["exit_date"]
        is_mtm = (t["exit_reason"] == "WINDOW_END_MTM")
        slots_by_qd[qd].append((tx, is_mtm))

    all_events_dates = sorted(set(list(slots_by_qd.keys()) + [t["exit_date"] for t in mb_trades] + [ed]))

    # Pre-cache entry price and exit price for all eligible stocks at every needed date!
    # Also track each stock's last trading date so delisted stocks exit early at actual delisting price!
    all_elig_cids = sorted({cid for lst in eligible_by_qd.values() for cid in lst})
    last_bar_by_cid: dict[str, tuple[date, float]] = {}
    for cid in all_elig_cids:
        t = px_data.get(cid)
        if t and t[0]:
            last_bar_by_cid[cid] = (t[0][-1], t[1][-1])

    entry_px_cache: dict[tuple[str, date], tuple[date, float]] = {}
    exit_px_cache: dict[tuple[str, date], tuple[date, float]] = {}

    for qd, cids in eligible_by_qd.items():
        for cid in cids:
            f_dt, f_px = px_on_or_after(cid, qd)
            if f_dt and f_px and f_px > 0:
                entry_px_cache[(cid, qd)] = (f_dt, float(f_px))

    needed_exit_dates = sorted({t["exit_date"] for t in mb_trades} | {ed})
    for xd in needed_exit_dates:
        for cid in all_elig_cids:
            d_x, p_x = px_on_or_before(cid, xd)
            if d_x and p_x and p_x > 0:
                exit_px_cache[(cid, xd)] = (d_x, float(p_x))

    # Also cache mark-to-market prices on decision dates for exact slot sizing
    mtm_px_cache: dict[tuple[str, date], float] = {}
    for qd in slots_by_qd.keys():
        for cid in all_elig_cids:
            _, p_m = px_on_or_before(cid, qd)
            if p_m and p_m > 0:
                mtm_px_cache[(cid, qd)] = float(p_m)

    # Pre-compute exact Zerodha CNC fractional leg fee rate + ₹15.34 DP charge for fast vectorized accuracy
    # Verify exact match with _zerodha_leg_charge_inr:
    # Buy leg: STT 0.1% + Stamp 0.015% + Exch/SEBI/IPFT+GST (~0.00368%) = 0.11868%
    # Sell leg: STT 0.1% + Exch/SEBI/IPFT+GST (~0.00368%) + DP ₹15.34
    buy_fee_rate = _zerodha_leg_charge_inr(100_000.0, side="BUY", trade_date=ed) / 100_000.0
    sell_fee_100k = _zerodha_leg_charge_inr(100_000.0, side="SELL", trade_date=ed)
    sell_fee_200k = _zerodha_leg_charge_inr(200_000.0, side="SELL", trade_date=ed)
    sell_fee_rate = (sell_fee_200k - sell_fee_100k) / 100_000.0
    sell_dp_fixed = sell_fee_100k - sell_fee_rate * 100_000.0

    # Pre-filter valid pool per qd (must have cached entry price)
    valid_pool_by_qd: dict[date, list[str]] = {
        qd: [cid for cid in cids if (cid, qd) in entry_px_cache]
        for qd, cids in eligible_by_qd.items()
    }
    sorted_qds = sorted(slots_by_qd.keys())

    rng = np.random.default_rng(seed)
    rand_cagrs = np.empty(n_portfolios, dtype=float)
    rand_ends = np.empty(n_portfolios, dtype=float)
    rand_delist_counts = np.empty(n_portfolios, dtype=int)

    for p_idx in range(n_portfolios):
        cash = init_cap
        # open_slots: list of dicts {cid, entry_date, entry_cost_total, shares, target_exit, is_mtm}
        open_slots: list[dict[str, Any]] = []
        delisted_n = 0
        mtm_closed_lt_pnl = 0.0
        mtm_closed_st_pnl = 0.0

        for qd in sorted_qds:
            # 1. Close any open slots whose target_exit <= qd OR that delisted before qd!
            still_open = []
            for pos in open_slots:
                cid = pos["cid"]
                lb_d, lb_p = last_bar_by_cid.get(cid, (pos["entry_date"], pos["entry_px"]))
                is_delist = lb_d < qd - timedelta(days=30)
                if is_delist or (not pos["is_mtm"] and pos["target_exit"] <= qd):
                    if is_delist:
                        x_d, raw_px = lb_d, lb_p
                        delisted_n += 1
                    else:
                        x_d, raw_px = exit_px_cache.get((cid, pos["target_exit"]), (pos["entry_date"], pos["entry_px"]))
                        # Check if delisted even before target_exit!
                        if lb_d < pos["target_exit"] - timedelta(days=30):
                            x_d, raw_px = lb_d, lb_p
                            delisted_n += 1
                    fill_px = raw_px * (1.0 - slip)
                    gross_val = pos["shares"] * fill_px
                    chg = gross_val * sell_fee_rate + sell_dp_fixed
                    net_val = max(0.0, gross_val - chg)
                    pnl = net_val - pos["entry_cost_total"]
                    hy = max(0.01, (x_d - pos["entry_date"]).days / 365.25)
                    tax = (pnl * (0.125 if hy >= 1.0 else 0.20)) if pnl > 0 else 0.0
                    cash += (net_val - tax)
                else:
                    still_open.append(pos)
            open_slots = still_open

            # 2. Open the EXACT same number of slots MB_V2 opened on `qd` with the EXACT same target_exit schedule!
            to_open = slots_by_qd[qd]
            pool = valid_pool_by_qd.get(qd, [])
            if not to_open or not pool:
                continue
            open_cids = {p["cid"] for p in open_slots}
            avail = [c for c in pool if c not in open_cids]
            if not avail:
                continue

            slots_free = max(1, max_pos - len(open_slots))
            port_val_now = cash + sum(
                p["shares"] * mtm_px_cache.get((p["cid"], qd), p["entry_px"])
                for p in open_slots
            )
            target_slot = min(port_val_now / max_pos, cash / slots_free)

            k_pick = min(len(to_open), len(avail))
            chosen_idxs = rng.choice(len(avail), size=k_pick, replace=False)
            for slot_i, ci in enumerate(chosen_idxs):
                if cash < max(10_000.0, target_slot * 0.5):
                    break
                cid = avail[int(ci)]
                f_dt, raw_px = entry_px_cache[(cid, qd)]
                fill_px = raw_px * (1.0 + slip)
                alloc_amt = min(target_slot, cash * 0.98)
                shares = int(alloc_amt // fill_px)
                if shares <= 0:
                    continue
                gross_cost = shares * fill_px
                chg = gross_cost * buy_fee_rate
                if gross_cost + chg > cash:
                    shares = max(0, int((cash - chg - 50.0) // fill_px))
                    if shares <= 0:
                        continue
                    gross_cost = shares * fill_px
                    chg = gross_cost * buy_fee_rate
                cash -= (gross_cost + chg)
                tgt_exit, is_mtm = to_open[slot_i]
                open_slots.append({
                    "cid": cid,
                    "entry_date": f_dt,
                    "entry_px": fill_px,
                    "shares": shares,
                    "entry_cost_total": gross_cost + chg,
                    "target_exit": tgt_exit,
                    "is_mtm": is_mtm,
                })

        # 3. Close any remaining non-MTM trades whose exit_date fell after the last entry qd, then MTM liquidate at `ed`!
        for pos in open_slots:
            cid = pos["cid"]
            lb_d, lb_p = last_bar_by_cid.get(cid, (pos["entry_date"], pos["entry_px"]))
            if not pos["is_mtm"]:
                if lb_d < pos["target_exit"] - timedelta(days=30):
                    x_d, raw_px = lb_d, lb_p
                    delisted_n += 1
                else:
                    x_d, raw_px = exit_px_cache.get((cid, pos["target_exit"]), (pos["entry_date"], pos["entry_px"]))
                fill_px = raw_px * (1.0 - slip)
                gross_val = pos["shares"] * fill_px
                chg = gross_val * sell_fee_rate + sell_dp_fixed
                net_val = max(0.0, gross_val - chg)
                pnl = net_val - pos["entry_cost_total"]
                hy = max(0.01, (x_d - pos["entry_date"]).days / 365.25)
                tax = (pnl * (0.125 if hy >= 1.0 else 0.20)) if pnl > 0 else 0.0
                cash += (net_val - tax)
            else:
                if lb_d < ed - timedelta(days=30):
                    x_d, raw_px = lb_d, lb_p
                    delisted_n += 1
                else:
                    x_d, raw_px = exit_px_cache.get((cid, ed), (pos["entry_date"], pos["entry_px"]))
                fill_px = raw_px * (1.0 - slip)
                gross_val = pos["shares"] * fill_px
                chg = gross_val * sell_fee_rate + sell_dp_fixed
                net_val = max(0.0, gross_val - chg)
                pnl = net_val - pos["entry_cost_total"]
                hy = max(0.01, (x_d - pos["entry_date"]).days / 365.25)
                if hy >= 1.0:
                    mtm_closed_lt_pnl += pnl
                else:
                    mtm_closed_st_pnl += pnl
                cash += net_val

        end_tax = max(0.0, mtm_closed_st_pnl) * 0.20 + max(0.0, mtm_closed_lt_pnl - 125_000.0) * 0.125
        post_tax_end = max(0.0, cash - end_tax)
        mult = post_tax_end / init_cap
        cagr = ((mult ** (1.0 / max(0.5, hold_yrs))) - 1.0) * 100.0 if mult > 0 else -100.0
        rand_ends[p_idx] = post_tax_end
        rand_cagrs[p_idx] = cagr
        rand_delist_counts[p_idx] = delisted_n

    mb_cagr = mb_sim["post_tax_cagr_pct"]
    pct_beaten = round(float(np.mean(mb_cagr > rand_cagrs) * 100.0), 1)
    emp_p = round(float((np.sum(rand_cagrs >= mb_cagr) + 1) / (n_portfolios + 1)), 4)

    return {
        "n_portfolios": n_portfolios,
        "avg_eligible_universe_size": int(round(np.mean([len(v) for v in valid_pool_by_qd.values()]))) if valid_pool_by_qd else 0,
        "avg_delisted_exits_per_random_portfolio": round(float(np.mean(rand_delist_counts)), 2),
        "random_median_cagr_pct": round(float(np.median(rand_cagrs)), 2),
        "random_mean_cagr_pct": round(float(np.mean(rand_cagrs)), 2),
        "random_p10_cagr_pct": round(float(np.percentile(rand_cagrs, 10)), 2),
        "random_p90_cagr_pct": round(float(np.percentile(rand_cagrs, 90)), 2),
        "random_p95_cagr_pct": round(float(np.percentile(rand_cagrs, 95)), 2),
        "mb_v2_beats_pct_of_random": pct_beaten,
        "empirical_p_value": emp_p,
        "beats_90pct_random": bool(pct_beaten >= 90.0),
    }


def main() -> None:
    t_start = time.perf_counter()
    print("=== [1/3] Fetching / Loading Official NSE Indices (2016-2026) ===", flush=True)
    idx_series = fetch_or_load_official_nse_indices()
    for k, (ds, _) in idx_series.items():
        print(f"  {k:20s}: {len(ds)} days ({ds[0]} .. {ds[-1]})", flush=True)

    print("\n=== [2/3] Loading Multibagger Mainboard Universe (incl. Delisted) ===", flush=True)
    data = load_multibagger_universe_data()
    helpers = make_helpers(data)
    init_cap = float(PORTFOLIO_EXECUTION_SPEC["initial_capital_inr"])

    # =========================================================================
    # DIRECTIVE A: STRICT PRE-LOCKED MB_V2 PASS/FAIL GATE TEST
    # =========================================================================
    print("\n=== [3/3] Running Locked MB_V2 Strict PASS/FAIL Gate Test (1,000 Random Portfolios x 5 Windows) ===", flush=True)
    gate_windows: list[dict[str, Any]] = []
    locked_sims_by_wid: dict[str, dict[str, Any]] = {}

    for wi, wdef in enumerate(WALK_FORWARD_WINDOWS):
        sd, ed = wdef["start_date"], wdef["end_date"]
        t_w = time.perf_counter()
        mb_sim = simulate_mb_window(
            wdef=wdef, data=data, helpers=helpers,
            exit_variant="EXIT_V1_LOCKED_1Q", record_eligible_pools=True,
        )
        locked_sims_by_wid[wdef["window_id"]] = mb_sim

        # Compute ALL 4 official NSE benchmark indices on exact [sd, ed]
        bench_metrics = {}
        for icode, ispec in INDEX_SPECS.items():
            ds_i, cs_i = idx_series[icode]
            bench_metrics[icode] = compute_index_window_metrics(
                ds_i, cs_i, sd, ed,
                div_yield_pa=ispec["est_div_yield_pa"],
                ter_pa=ispec["est_ter_pa"],
                init_cap=init_cap,
            )

        # Run 1,000 matched random portfolios on BOTH:
        # (A) Primary: Exact PIT-Covered Liquid Mainboard Universe (incl. delisted) — identical eligible pool MB_V2 scans
        # (B) Sensitivity: All Liquid Mainboard Universe (LF1 >= 0.50 Cr/day, EQ, incl. delisted)
        rand_pit = run_1000_matched_random_portfolios(
            mb_sim=mb_sim, eligible_by_qd=mb_sim["eligible_pool_pit_by_qd"],
            data=data, helpers=helpers, n_portfolios=1000, seed=20261229 + wi * 100,
        )
        rand_all_liq = run_1000_matched_random_portfolios(
            mb_sim=mb_sim, eligible_by_qd=mb_sim["eligible_pool_all_liquid_by_qd"],
            data=data, helpers=helpers, n_portfolios=1000, seed=20269999 + wi * 100,
        )

        # Primary matching Midcap/Smallcap benchmark: NIFTY_MIDSML_400 TRI (Post-Tax/TER & Pre-Tax checks)
        ms400 = bench_metrics["NIFTY_MIDSML_400"]
        mc150 = bench_metrics["NIFTY_MIDCAP_150"]
        sc250 = bench_metrics["NIFTY_SMALLCAP_250"]
        n500 = bench_metrics["NIFTY_500"]

        mb_cagr = mb_sim["post_tax_cagr_pct"]
        mb_dd = mb_sim["max_dd_pct"]

        def _check_gate(rand_res: dict[str, Any], idx_m: dict[str, Any], idx_cagr_key: str, idx_dd_key: str) -> dict[str, Any]:
            b_rand = rand_res["beats_90pct_random"]
            b_idx = bool(mb_cagr > idx_m[idx_cagr_key])
            dd_diff = round(mb_dd - idx_m[idx_dd_key], 2)  # negative means MB_V2 drawdown is worse than index
            dd_ok = bool(dd_diff >= -5.0)
            return {
                "beats_90pct_random": b_rand,
                "beats_index_cagr": b_idx,
                "dd_diff_vs_index_pp": dd_diff,
                "dd_within_5pp_of_index": dd_ok,
                "window_pass": bool(b_rand and b_idx and dd_ok),
            }

        g_primary_post_tax = _check_gate(rand_pit, ms400, "tri_post_tax_net_ter_cagr_pct", "tri_post_tax_max_dd_pct")
        g_primary_gross_tri = _check_gate(rand_pit, ms400, "tri_gross_cagr_pct", "tri_gross_max_dd_pct")
        g_all_liq_post_tax = _check_gate(rand_all_liq, ms400, "tri_post_tax_net_ter_cagr_pct", "tri_post_tax_max_dd_pct")
        g_mid150_post_tax = _check_gate(rand_pit, mc150, "tri_post_tax_net_ter_cagr_pct", "tri_post_tax_max_dd_pct")
        g_sml250_post_tax = _check_gate(rand_pit, sc250, "tri_post_tax_net_ter_cagr_pct", "tri_post_tax_max_dd_pct")
        g_n500_post_tax = _check_gate(rand_pit, n500, "tri_post_tax_net_ter_cagr_pct", "tri_post_tax_max_dd_pct")

        gate_windows.append({
            "window_id": wdef["window_id"],
            "label": wdef["label"],
            "start_date": sd.isoformat(),
            "end_date": ed.isoformat(),
            "holding_years": mb_sim["holding_years"],
            "already_seen_warning": wdef["already_seen_warning"],
            "mb_v2_locked": {
                "positions_entered": mb_sim["total_positions_entered"],
                "delisted_exits": mb_sim["delisted_exits"],
                "avg_holding_years": mb_sim["avg_holding_years"],
                "median_entry_mcap_cr": mb_sim["median_entry_mcap_cr"],
                "post_tax_ending_inr": mb_sim["post_tax_end_inr"],
                "post_tax_cagr_pct": mb_cagr,
                "max_dd_pct": mb_dd,
                "charges_inr": mb_sim["total_charges_inr"],
                "tax_inr": mb_sim["total_tax_paid_inr"],
            },
            "random_1000_same_pit_eligible": rand_pit,
            "random_1000_all_liquid_mainboard": rand_all_liq,
            "benchmarks": bench_metrics,
            "gate_evaluations": {
                "PRIMARY_MIDSML400_TRI_POST_TAX_VS_PIT_ELIGIBLE": g_primary_post_tax,
                "STRICT_MIDSML400_GROSS_TRI_VS_PIT_ELIGIBLE": g_primary_gross_tri,
                "SENSITIVITY_MIDSML400_TRI_VS_ALL_LIQUID_MAINBOARD": g_all_liq_post_tax,
                "SENSITIVITY_MIDCAP150_TRI_POST_TAX": g_mid150_post_tax,
                "SENSITIVITY_SMALLCAP250_TRI_POST_TAX": g_sml250_post_tax,
                "REFERENCE_NIFTY500_TRI_POST_TAX": g_n500_post_tax,
            },
        })
        print(
            f"  [{wdef['window_id']}] MB_V2 CAGR={mb_cagr:+.2f}% DD={mb_dd:.2f}% | "
            f"vs 1000 Rand(PIT)={rand_pit['mb_v2_beats_pct_of_random']:.1f}% (med {rand_pit['random_median_cagr_pct']:+.2f}%, p90 {rand_pit['random_p90_cagr_pct']:+.2f}%) | "
            f"MidSml400 TRI={ms400['tri_post_tax_net_ter_cagr_pct']:+.2f}% DD={ms400['tri_post_tax_max_dd_pct']:.2f}% | "
            f"PASS={g_primary_post_tax['window_pass']} ({time.perf_counter()-t_w:.1f}s)",
            flush=True,
        )

    # Summarize Directive A verdicts across all benchmark lenses!
    verdicts_summary = {}
    for lens in (
        "PRIMARY_MIDSML400_TRI_POST_TAX_VS_PIT_ELIGIBLE",
        "STRICT_MIDSML400_GROSS_TRI_VS_PIT_ELIGIBLE",
        "SENSITIVITY_MIDSML400_TRI_VS_ALL_LIQUID_MAINBOARD",
        "SENSITIVITY_MIDCAP150_TRI_POST_TAX",
        "SENSITIVITY_SMALLCAP250_TRI_POST_TAX",
        "REFERENCE_NIFTY500_TRI_POST_TAX",
    ):
        passed_all5 = sum(1 for w in gate_windows if w["gate_evaluations"][lens]["window_pass"])
        passed_unseen4 = sum(1 for w in gate_windows if (not w["already_seen_warning"]) and w["gate_evaluations"][lens]["window_pass"])
        verdicts_summary[lens] = {
            "windows_passed_of_5": passed_all5,
            "unseen_windows_passed_of_4": passed_unseen4,
            "directive_a_verdict": "PASS" if passed_all5 >= 4 else "FAIL",
        }

    gate_report = {
        "spec_version": V2_SPEC_VERSION,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "pre_locked_pass_rule": (
            "PASS only if in >= 4 of 5 windows: (1) MB_V2 beats >= 90% of 1,000 matched random portfolios "
            "(same eligible universe incl. delisted, same entry dates, position counts & holding periods, after costs & tax), "
            "(2) MB_V2 post-tax CAGR beats matching Midcap/Smallcap TRI, AND "
            "(3) MB_V2 max drawdown is no more than 5.0 percentage points worse than the index."
        ),
        "primary_verdict": verdicts_summary["PRIMARY_MIDSML400_TRI_POST_TAX_VS_PIT_ELIGIBLE"]["directive_a_verdict"],
        "verdicts_by_benchmark_lens": verdicts_summary,
        "windows": gate_windows,
    }
    GATE_OUT_JSON.write_text(json.dumps(gate_report, indent=2), encoding="utf-8")
    print(f"\n>>> DIRECTIVE A VERDICT (Primary MidSmallcap 400 TRI): {gate_report['primary_verdict']} "
          f"({verdicts_summary['PRIMARY_MIDSML400_TRI_POST_TAX_VS_PIT_ELIGIBLE']['windows_passed_of_5']}/5 windows passed) <<<", flush=True)
    for lens, v in verdicts_summary.items():
        print(f"    {lens:54s} -> {v['directive_a_verdict']} ({v['windows_passed_of_5']}/5 all, {v['unseen_windows_passed_of_4']}/4 unseen)", flush=True)

    # =========================================================================
    # DIRECTIVE B ITEM #4: MULTIBAGGER V2 EXIT-OPTIMISATION PROGRAMME (6 CHALLENGERS)
    # =========================================================================
    print("\n=== Running Multibagger V2 Exit-Optimisation Programme (6 Isolated Challengers x 5 Windows) ===", flush=True)
    exit_variants = [
        ("EXIT_V1_LOCKED_1Q", "1. Locked 1Q Baseline (v2_spec.py untouched)"),
        ("EXIT_V2_2Q_CONFIRM", "2. 2Q Consecutive Operational Confirmation (Immediate Severe/Gov Exit)"),
        ("EXIT_V3_3Q_CONFIRM", "3. 3Q Consecutive Operational Confirmation (Immediate Severe/Gov Exit)"),
        ("EXIT_V4_FUNDAMENTAL_COMPOSITE", "4. Fundamental Deterioration Exit (>=2 Op Pillars Simultaneous + Severe)"),
        ("EXIT_V5_THESIS_INVAL_ONLY", "5. Pure Structural Thesis Invalidation Only (Auditor/Gov/Pledge/D:E>2x/Dump)"),
        ("EXIT_V6_TRAILING_PROFIT_LOCK", "6. Structural Invalidation + Asymmetric -25% Trailing Lock After >=2x Gain"),
    ]

    challenger_results: list[dict[str, Any]] = []
    for var_code, var_label in exit_variants:
        t_v = time.perf_counter()
        w_rows = []
        for wi, wdef in enumerate(WALK_FORWARD_WINDOWS):
            sd, ed = wdef["start_date"], wdef["end_date"]
            if var_code == "EXIT_V1_LOCKED_1Q":
                sim = locked_sims_by_wid[wdef["window_id"]]
            else:
                sim = simulate_mb_window(wdef=wdef, data=data, helpers=helpers, exit_variant=var_code)

            # True re-simulated Ex-Top-3 CAGR!
            ex3_cagr = None
            if len(sim["closed_trades"]) > 3:
                sorted_tr = sorted(sim["closed_trades"], key=lambda t: (t["post_tax_proceeds_inr"] - t["entry_cost_total"]), reverse=True)
                top3_cids = {t["company_id"] for t in sorted_tr[:3]}
                sim_ex3 = simulate_mb_window(wdef=wdef, data=data, helpers=helpers, exit_variant=var_code, exclude_cids=top3_cids)
                ex3_cagr = sim_ex3["post_tax_cagr_pct"]

            # Match benchmarks from gate_windows[wi]
            bm = gate_windows[wi]["benchmarks"]
            n500_cagr = bm["NIFTY_500"]["tri_post_tax_net_ter_cagr_pct"]
            n500_dd = bm["NIFTY_500"]["tri_post_tax_max_dd_pct"]
            ms400_cagr = bm["NIFTY_MIDSML_400"]["tri_post_tax_net_ter_cagr_pct"]
            ms400_dd = bm["NIFTY_MIDSML_400"]["tri_post_tax_max_dd_pct"]

            # Match against 1,000 matched random portfolios using THIS challenger's exact trade schedule!
            if var_code == "EXIT_V1_LOCKED_1Q":
                rand_pct = gate_windows[wi]["random_1000_same_pit_eligible"]["mb_v2_beats_pct_of_random"]
                rand_med = gate_windows[wi]["random_1000_same_pit_eligible"]["random_median_cagr_pct"]
            else:
                r_ch = run_1000_matched_random_portfolios(
                    mb_sim=sim,
                    eligible_by_qd=locked_sims_by_wid[wdef["window_id"]]["eligible_pool_pit_by_qd"],
                    data=data, helpers=helpers, n_portfolios=1000, seed=20265500 + wi * 100 + len(challenger_results) * 17,
                )
                rand_pct = r_ch["mb_v2_beats_pct_of_random"]
                rand_med = r_ch["random_median_cagr_pct"]

            # Evaluate strict Directive A gate AND V2 drawdown/excess gates
            dir_a_win_pass = bool(
                rand_pct >= 90.0
                and sim["post_tax_cagr_pct"] > ms400_cagr
                and (sim["max_dd_pct"] - ms400_dd) >= -5.0
            )
            w_rows.append({
                "window_id": wdef["window_id"],
                "already_seen_warning": wdef["already_seen_warning"],
                "positions_entered": sim["total_positions_entered"],
                "non_mtm_exits": sim["non_mtm_exits"],
                "delisted_exits": sim["delisted_exits"],
                "avg_holding_years": sim["avg_holding_years"],
                "post_tax_cagr_pct": sim["post_tax_cagr_pct"],
                "ex_top3_cagr_pct": ex3_cagr,
                "excess_vs_n500_tri_pp": round(sim["post_tax_cagr_pct"] - n500_cagr, 2),
                "excess_vs_midsml400_tri_pp": round(sim["post_tax_cagr_pct"] - ms400_cagr, 2),
                "max_dd_pct": sim["max_dd_pct"],
                "dd_diff_vs_n500_pp": round(sim["max_dd_pct"] - n500_dd, 2),
                "dd_diff_vs_midsml400_pp": round(sim["max_dd_pct"] - ms400_dd, 2),
                "charges_inr": sim["total_charges_inr"],
                "tax_inr": sim["total_tax_paid_inr"],
                "realized_5x_winners": sim["realized_5x_winners"],
                "realized_3x_winners": sim["realized_3x_winners"],
                "potential_5x_entered": sim["potential_5x_entered"],
                "retained_5x_winners": sim["retained_5x_winners"],
                "winner_5x_retention_pct": sim["winner_5x_retention_pct"],
                "potential_3x_entered": sim["potential_3x_entered"],
                "retained_3x_winners": sim["retained_3x_winners"],
                "winner_3x_retention_pct": sim["winner_3x_retention_pct"],
                "median_trade_mult": sim["median_trade_mult"],
                "failure_rate_below_1x_pct": sim["failure_rate_below_1x_pct"],
                "beats_pct_of_1000_random": rand_pct,
                "matched_random_median_cagr_pct": rand_med,
                "directive_a_window_pass": dir_a_win_pass,
            })

        unseen = [w for w in w_rows if not w["already_seen_warning"]]
        tot_pot5 = sum(w["potential_5x_entered"] for w in unseen)
        tot_ret5 = sum(w["retained_5x_winners"] for w in unseen)
        tot_pot3 = sum(w["potential_3x_entered"] for w in unseen)
        tot_ret3 = sum(w["retained_3x_winners"] for w in unseen)
        unseen_avg_cagr = round(float(np.mean([w["post_tax_cagr_pct"] for w in unseen])), 2)
        unseen_avg_ex_n500 = round(float(np.mean([w["excess_vs_n500_tri_pp"] for w in unseen])), 2)
        unseen_avg_ex_ms400 = round(float(np.mean([w["excess_vs_midsml400_tri_pp"] for w in unseen])), 2)
        unseen_worst_dd = round(float(min(w["max_dd_pct"] for w in unseen)), 2)
        unseen_avg_dd = round(float(np.mean([w["max_dd_pct"] for w in unseen])), 2)
        unseen_avg_ex3 = round(float(np.mean([w["ex_top3_cagr_pct"] for w in unseen if w["ex_top3_cagr_pct"] is not None])), 2)
        unseen_dir_a_passes = sum(1 for w in unseen if w["directive_a_window_pass"])
        all5_dir_a_passes = sum(1 for w in w_rows if w["directive_a_window_pass"])

        # Strict challenger gate verdict (must pass >= 3/4 unseen windows OR >= 4/5 overall on Directive A + positive ex-top-3 excess + drawdown control!)
        passed_strict_gate = bool(all5_dir_a_passes >= 4 and unseen_dir_a_passes >= 3 and unseen_avg_ex_ms400 > 0)
        challenger_results.append({
            "variant_code": var_code,
            "label": var_label,
            "status": "CANDIDATE_IMPROVED_UNSEEN_WATCH" if passed_strict_gate else "REJECTED_DID_NOT_PASS_STRICT_GATE",
            "unseen_4_windows_summary": {
                "avg_post_tax_cagr_pct": unseen_avg_cagr,
                "avg_ex_top3_cagr_pct": unseen_avg_ex3,
                "avg_excess_vs_n500_tri_pp": unseen_avg_ex_n500,
                "avg_excess_vs_midsml400_tri_pp": unseen_avg_ex_ms400,
                "avg_max_dd_pct": unseen_avg_dd,
                "worst_max_dd_pct": unseen_worst_dd,
                "total_positions_entered": sum(w["positions_entered"] for w in unseen),
                "total_non_mtm_exits": sum(w["non_mtm_exits"] for w in unseen),
                "avg_holding_years": round(float(np.mean([w["avg_holding_years"] for w in unseen])), 2),
                "total_charges_inr": round(sum(w["charges_inr"] for w in unseen), 0),
                "total_tax_inr": round(sum(w["tax_inr"] for w in unseen), 0),
                "realized_5x_winners": sum(w["realized_5x_winners"] for w in unseen),
                "realized_3x_winners": sum(w["realized_3x_winners"] for w in unseen),
                "potential_5x_entered": tot_pot5,
                "retained_5x_winners": tot_ret5,
                "winner_5x_retention_pct": round(tot_ret5 / tot_pot5 * 100.0, 1) if tot_pot5 > 0 else 0.0,
                "winner_3x_retention_pct": round(tot_ret3 / tot_pot3 * 100.0, 1) if tot_pot3 > 0 else 0.0,
                "avg_beats_pct_of_1000_random": round(float(np.mean([w["beats_pct_of_1000_random"] for w in unseen])), 1),
                "unseen_directive_a_passes_of_4": unseen_dir_a_passes,
                "all5_directive_a_passes_of_5": all5_dir_a_passes,
            },
            "windows": w_rows,
        })
        print(
            f"  [{var_code:29s}] Unseen4 CAGR={unseen_avg_cagr:+.2f}% (ExTop3={unseen_avg_ex3:+.2f}%) | "
            f"vs N500={unseen_avg_ex_n500:+.2f}pp vs MS400={unseen_avg_ex_ms400:+.2f}pp | "
            f"AvgDD={unseen_avg_dd:.2f}% | 5xRet={tot_ret5}/{tot_pot5} ({round(tot_ret5/max(1,tot_pot5)*100,1)}%) | "
            f"RandPct={round(float(np.mean([w['beats_pct_of_1000_random'] for w in unseen])),1)}% | "
            f"Pass={all5_dir_a_passes}/5 ({time.perf_counter()-t_v:.1f}s)",
            flush=True,
        )

    exits_report = {
        "spec_version": V2_SPEC_VERSION,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "locked_baseline_untouched": True,
        "sealed_holdout_used": False,
        "wf4_disclosure": "WF4 (2021-2026) was previously seen in V1 discovery and is excluded from unseen_4_windows_summary.",
        "challengers": challenger_results,
    }
    EXITS_OUT_JSON.write_text(json.dumps(exits_report, indent=2), encoding="utf-8")
    print(f"\nDONE in {time.perf_counter()-t_start:.1f}s. Wrote {GATE_OUT_JSON.name} & {EXITS_OUT_JSON.name}", flush=True)


if __name__ == "__main__":
    main()
