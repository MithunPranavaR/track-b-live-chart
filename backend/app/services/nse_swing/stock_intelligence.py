"""Complete Individual Stock Intelligence, 12-Method Diagnostic Matrix, Deterministic Pattern
Recognition, and Zero-Lookahead Multi-Timeframe Analysis (`STOCK_INTELLIGENCE_VERSION = 2.0.0`).

STRICT STRATEGY & HONESTY LOCKS:
- Long-only NSE cash equity swing strategy (max 5 NSE trading sessions).
- M02 Pullback Trading: strictly DISABLED_BY_POLICY (zero standalone signal, zero weight).
- M09 Volatility & ATR: strictly DISABLED_BY_POLICY (ZERO ATR computed anywhere).
- M08 Support & Resistance: strictly CONTEXT_ONLY (zero standalone entry/bonus).
- Pattern recognition: deterministic structural/range/flag/cup/ORB breakouts ONLY; ZERO candlestick shapes.
- Missing NSE delivery data = `NOT_EVALUABLE` (NEVER 0); never infer institutional buyer identity.
- M11 strictly separates stock-specific futures/deals from market-wide FII/DII participant statistics.
- Zero look-ahead: all daily bars filtered `<= trade_date`, intraday 15m bars `<= trade_date 15:30 IST`,
  and news/filings filtered `<= trade_date 23:59:59 IST`.
"""
from __future__ import annotations

import math
import statistics
from datetime import date, datetime, time, timedelta
from typing import Any

from app.services.nse_swing.calendar_service import IST, ORB_15M_CLOSE_IST, REGULAR_CLOSE_IST, REGULAR_OPEN_IST
from app.services.nse_swing.feature_engine import (
    _ema_series,
    evaluate_intraday_orb_confirmation,
)

STOCK_INTELLIGENCE_VERSION = "2.0.0"


def classify_market_cap_bucket(memberships: list[str] | None) -> str:
    """Classify cap bucket deterministically from official Nifty index memberships."""
    mset = {str(x).upper() for x in (memberships or [])}
    if "NIFTY_50" in mset or "NIFTY_NEXT_50" in mset:
        return "LARGE_CAP"
    if "NIFTY_MIDCAP_150" in mset:
        return "MID_CAP"
    if "NIFTY_SMALLCAP_250" in mset:
        return "SMALL_CAP"
    return "SECTOR_INDEX_MEMBER"


def _to_ist(dt: datetime | date | str | None) -> datetime | None:
    if dt is None:
        return None
    if isinstance(dt, str):
        raw = dt.strip()
        if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
            return datetime.combine(date.fromisoformat(raw), time(0, 0), tzinfo=IST)
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            return dt.replace(tzinfo=IST)
        return dt.astimezone(IST)
    if isinstance(dt, date):
        return datetime.combine(dt, time(0, 0), tzinfo=IST)
    return None


def build_five_session_activity(
    bars: list[dict[str, Any]],
    delivery_records: list[dict[str, Any]] | None,
    nifty_bars: list[dict[str, Any]] | None,
    benchmark_5d_return: float | None,
    trade_date: date,
) -> dict[str, Any]:
    """Build exact 5-session OHLCV, volume expansion, delivery & RS activity table."""
    ordered = sorted([b for b in bars if b["trade_date"] <= trade_date], key=lambda x: x["trade_date"])
    if not ordered:
        return {
            "sessions_evaluated": 0,
            "rows": [],
            "summary": {
                "compounded_5d_return_pct": None,
                "high_5d": None,
                "low_5d": None,
                "range_5d_pct": None,
                "cumulative_5d_volume": 0,
                "avg_relative_volume_5d": None,
                "valid_delivery_days": "0/0",
                "nifty_5d_return_pct": None,
                "rs_vs_nifty_5d_pp": None,
                "rs_vs_benchmark_5d_pp": None,
            },
            "institutional_identity_disclaimer": (
                "Exchange delivery percentage and bulk/block disclosures confirm cash-market participation only; "
                "never infer specific institutional accumulation without official exchange attribution."
            ),
        }

    deliv_by_date: dict[date, dict[str, Any]] = {}
    for d in (delivery_records or []):
        td = d["trade_date"]
        if td <= trade_date:
            deliv_by_date[td] = d

    window_start = max(0, len(ordered) - 5)
    rows: list[dict[str, Any]] = []
    rel_vols: list[float] = []
    valid_deliv_cnt = 0

    for idx in range(window_start, len(ordered)):
        b = ordered[idx]
        td = b["trade_date"]
        o_p = float(b["open"])
        h_p = float(b["high"])
        l_p = float(b["low"])
        c_p = float(b["close"])
        vol = int(b.get("volume") or 0)
        turnover = float(b.get("turnover") if b.get("turnover") is not None else (c_p * vol))

        prev_close = float(ordered[idx - 1]["close"]) if idx > 0 else None
        abs_chg = round(c_p - prev_close, 2) if prev_close is not None else None
        pct_chg = round(((c_p / prev_close) - 1.0) * 100.0, 2) if (prev_close and prev_close > 0) else None

        # Prior up to 20 sessions STRICTLY EXCLUDING current bar `idx`
        prior_vol_slice = [int(ordered[j].get("volume") or 0) for j in range(max(0, idx - 20), idx)]
        prior_20_avg_vol = round(sum(prior_vol_slice) / len(prior_vol_slice), 2) if len(prior_vol_slice) >= 5 else None
        rel_vol = round(vol / prior_20_avg_vol, 2) if (prior_20_avg_vol and prior_20_avg_vol > 0) else None
        if rel_vol is not None:
            rel_vols.append(rel_vol)

        # Delivery strictly by exact session date; prior 20D median excludes current `td`
        d_rec = deliv_by_date.get(td)
        if d_rec and d_rec.get("delivery_pct") is not None:
            deliv_status = "AVAILABLE"
            deliv_pct = round(float(d_rec["delivery_pct"]), 2)
            deliv_qty = int(d_rec["deliverable_quantity"]) if d_rec.get("deliverable_quantity") is not None else None
            valid_deliv_cnt += 1
            prior_deliv_vals = [
                float(deliv_by_date[ordered[j]["trade_date"]]["delivery_pct"])
                for j in range(max(0, idx - 20), idx)
                if ordered[j]["trade_date"] in deliv_by_date
                and deliv_by_date[ordered[j]["trade_date"]].get("delivery_pct") is not None
            ]
            own_med = round(float(statistics.median(prior_deliv_vals)), 2) if prior_deliv_vals else None
            deliv_exp = round(deliv_pct / own_med, 2) if (own_med and own_med > 0) else None
        else:
            deliv_status = "NOT_EVALUABLE"
            deliv_pct = None
            deliv_qty = None
            own_med = None
            deliv_exp = None

        # Deterministic plain-English per-session interpretation
        is_up = (pct_chg is not None and pct_chg > 0) or (pct_chg is None and c_p >= o_p)
        is_down = pct_chg is not None and pct_chg < 0
        if rel_vol is not None and rel_vol >= 1.5 and is_up:
            if deliv_exp is not None and deliv_exp >= 1.0:
                interp = f"High-volume advance ({rel_vol:.2f}x) with above-median delivery ({deliv_pct:.1f}% vs {own_med:.1f}% med)"
            elif deliv_status == "NOT_EVALUABLE":
                interp = f"High-volume advance ({rel_vol:.2f}x); delivery NOT_EVALUABLE"
            else:
                interp = f"High-volume advance ({rel_vol:.2f}x) with soft delivery ({deliv_exp:.2f}x med)" if deliv_exp else f"High-volume advance ({rel_vol:.2f}x)"
        elif rel_vol is not None and rel_vol >= 1.5 and is_down:
            interp = f"High-volume decline ({rel_vol:.2f}x prior 20D avg) — supply/distribution caution"
        elif is_up:
            interp = (
                f"Modest advance on {rel_vol:.2f}x vol" if rel_vol is not None else "Advance (insufficient 20D baseline)"
            ) + ("; delivery NOT_EVALUABLE" if deliv_status == "NOT_EVALUABLE" else f"; delivery {deliv_pct:.1f}%")
        elif is_down:
            interp = (
                f"Pullback/decline on {rel_vol:.2f}x vol" if rel_vol is not None else "Decline (insufficient 20D baseline)"
            ) + ("; delivery NOT_EVALUABLE" if deliv_status == "NOT_EVALUABLE" else f"; delivery {deliv_pct:.1f}%")
        else:
            interp = "Flat session" + ("; delivery NOT_EVALUABLE" if deliv_status == "NOT_EVALUABLE" else "")

        rows.append({
            "trade_date": td.isoformat(),
            "open": round(o_p, 2),
            "high": round(h_p, 2),
            "low": round(l_p, 2),
            "close": round(c_p, 2),
            "abs_change": abs_chg,
            "pct_change": pct_chg,
            "volume": vol,
            "prior_20d_avg_volume": prior_20_avg_vol,
            "relative_volume": rel_vol,
            "turnover_inr": round(turnover, 2),
            "deliverable_quantity": deliv_qty,
            "delivery_pct": deliv_pct,
            "own_20d_delivery_median_pct": own_med,
            "delivery_expansion_ratio": deliv_exp,
            "delivery_status": deliv_status,
            "interpretation": interp,
        })

    recent_bars = ordered[window_start:]
    comp_5d = (
        round(((ordered[-1]["close"] / ordered[-6]["close"]) - 1.0) * 100.0, 2)
        if len(ordered) >= 6 and ordered[-6]["close"] > 0
        else None
    )
    high_5d = round(max(float(b["high"]) for b in recent_bars), 2)
    low_5d = round(min(float(b["low"]) for b in recent_bars), 2)
    range_5d_pct = round(((high_5d - low_5d) / low_5d) * 100.0, 2) if low_5d > 0 else None

    nifty_ord = sorted([b for b in (nifty_bars or []) if b["trade_date"] <= trade_date], key=lambda x: x["trade_date"])
    nifty_5d_pct = (
        round(((nifty_ord[-1]["close"] / nifty_ord[-6]["close"]) - 1.0) * 100.0, 2)
        if len(nifty_ord) >= 6 and nifty_ord[-6]["close"] > 0
        else None
    )
    rs_nifty_pp = round(comp_5d - nifty_5d_pct, 2) if (comp_5d is not None and nifty_5d_pct is not None) else None
    bench_5d_pct = round(benchmark_5d_return * 100.0, 2) if benchmark_5d_return is not None else None
    rs_bench_pp = round(comp_5d - bench_5d_pct, 2) if (comp_5d is not None and bench_5d_pct is not None) else None

    return {
        "sessions_evaluated": len(rows),
        "rows": rows,
        "summary": {
            "compounded_5d_return_pct": comp_5d,
            "high_5d": high_5d,
            "low_5d": low_5d,
            "range_5d_pct": range_5d_pct,
            "cumulative_5d_volume": sum(r["volume"] for r in rows),
            "avg_relative_volume_5d": round(sum(rel_vols) / len(rel_vols), 2) if rel_vols else None,
            "valid_delivery_days": f"{valid_deliv_cnt}/{len(rows)}",
            "nifty_5d_return_pct": nifty_5d_pct,
            "rs_vs_nifty_5d_pp": rs_nifty_pp,
            "rs_vs_benchmark_5d_pp": rs_bench_pp,
        },
        "institutional_identity_disclaimer": (
            "Exchange delivery percentage and bulk/block disclosures confirm cash-market participation only; "
            "institutional buyer identity is never inferred."
        ),
    }


def _pearson_corr(xs: list[float], ys: list[float]) -> float | None:
    """Compute finite-sample Pearson correlation coefficient r (returns None if n < 4 or zero variance)."""
    n = min(len(xs), len(ys))
    if n < 4:
        return None
    mx = sum(xs[:n]) / n
    my = sum(ys[:n]) / n
    num = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
    dx = math.sqrt(sum((xs[i] - mx) ** 2 for i in range(n)))
    dy = math.sqrt(sum((ys[i] - my) ** 2 for i in range(n)))
    if dx <= 1e-12 or dy <= 1e-12:
        return None
    return round(num / (dx * dy), 3)


def build_two_week_activity(
    bars: list[dict[str, Any]],
    delivery_records: list[dict[str, Any]] | None,
    nifty_bars: list[dict[str, Any]] | None,
    benchmark_5d_return: float | None,
    trade_date: date,
    events_in_window: list[dict[str, Any]] | None = None,
    window_sessions: int = 10,
) -> dict[str, Any]:
    """Build exact 2-week (10 NSE business days) price, %, volume, date, weekday, delivery & event-linked insight."""
    ordered = sorted([b for b in bars if b["trade_date"] <= trade_date], key=lambda x: x["trade_date"])
    if not ordered:
        return {
            "sessions_evaluated": 0,
            "window_label": "Last 2 Weeks (10 NSE Business Days)",
            "rows": [],
            "summary": {
                "compounded_10d_return_pct": None,
                "compounded_5d_return_pct": None,
                "high_10d": None,
                "low_10d": None,
                "range_10d_pct": None,
                "cumulative_10d_volume": 0,
                "avg_daily_volume_10d": 0,
                "avg_relative_volume_10d": None,
                "avg_delivery_pct_10d": None,
                "valid_delivery_days": "0/0",
                "nifty_10d_return_pct": None,
                "rs_vs_nifty_10d_pp": None,
                "up_days": 0,
                "down_days": 0,
                "flat_days": 0,
            },
            "insight": {
                "risk_stance": "INSUFFICIENT_DATA",
                "headline": "Insufficient trading sessions available for 2-week analysis.",
                "why_its_happening": "Fewer than 2 sessions stored in database for this symbol.",
                "practical_take": "Wait for sufficient official NSE OHLCV history before assessing price-volume behavior.",
                "price_volume_corr_r": None,
                "price_volume_relation": "NOT_EVALUABLE",
                "price_delivery_corr_r": None,
                "up_day_avg_rvol": None,
                "down_day_avg_rvol": None,
                "up_day_avg_delivery_pct": None,
                "down_day_avg_delivery_pct": None,
                "event_sessions_count": 0,
                "event_catalyst_linkage": "No official NSE filings linked in this 2-week window.",
                "key_takeaways": [],
            },
            "institutional_identity_disclaimer": (
                "Exchange delivery percentage and volume expansion confirm cash-market participation only; "
                "institutional buyer identity is never inferred."
            ),
        }

    deliv_by_date: dict[date, dict[str, Any]] = {}
    for d in (delivery_records or []):
        td = d["trade_date"]
        if td <= trade_date:
            deliv_by_date[td] = d

    events_by_date: dict[str, list[dict[str, Any]]] = {}
    for ev in (events_in_window or []):
        ed_key = str(ev.get("reaction_session_date") or ev.get("announcement_date") or ev.get("event_date") or "")[:10]
        if ed_key:
            events_by_date.setdefault(ed_key, []).append(
                {
                    "canonical_event_key": ev.get("canonical_event_key") or "corporate_event",
                    "headline": str(ev.get("headline") or ev.get("title") or "")[:140],
                    "source_event_group": ev.get("source_event_group") or "",
                }
            )

    n_win = max(1, int(window_sessions))
    window_start = max(0, len(ordered) - n_win)
    base_close = (
        float(ordered[window_start - 1]["close"])
        if window_start > 0 and float(ordered[window_start - 1]["close"]) > 0
        else float(ordered[window_start]["open"])
    )

    rows: list[dict[str, Any]] = []
    rel_vols: list[float] = []
    deliv_vals: list[float] = []
    valid_deliv_cnt = 0
    up_days = 0
    down_days = 0
    flat_days = 0
    up_rvols: list[float] = []
    down_rvols: list[float] = []
    up_delivs: list[float] = []
    down_delivs: list[float] = []
    up_rets: list[float] = []
    down_rets: list[float] = []
    corr_rets_v: list[float] = []
    corr_rvols: list[float] = []
    corr_rets_d: list[float] = []
    corr_delivs: list[float] = []
    event_sessions: list[dict[str, Any]] = []

    for idx in range(window_start, len(ordered)):
        b = ordered[idx]
        td: date = b["trade_date"]
        td_iso = td.isoformat()
        dow = td.strftime("%a")
        o_p = float(b["open"])
        h_p = float(b["high"])
        l_p = float(b["low"])
        c_p = float(b["close"])
        vol = int(b.get("volume") or 0)
        turnover = float(b.get("turnover") if b.get("turnover") is not None else (c_p * vol))

        prev_close = float(ordered[idx - 1]["close"]) if idx > 0 else None
        abs_chg = round(c_p - prev_close, 2) if prev_close is not None else None
        pct_chg = round(((c_p / prev_close) - 1.0) * 100.0, 2) if (prev_close and prev_close > 0) else None
        cum_ret = round(((c_p / base_close) - 1.0) * 100.0, 2) if base_close > 0 else None

        prior_vol_slice = [int(ordered[j].get("volume") or 0) for j in range(max(0, idx - 20), idx)]
        prior_20_avg_vol = round(sum(prior_vol_slice) / len(prior_vol_slice), 2) if len(prior_vol_slice) >= 5 else None
        rel_vol = round(vol / prior_20_avg_vol, 2) if (prior_20_avg_vol and prior_20_avg_vol > 0) else None
        if rel_vol is not None:
            rel_vols.append(rel_vol)

        d_rec = deliv_by_date.get(td)
        if d_rec and d_rec.get("delivery_pct") is not None:
            deliv_status = "AVAILABLE"
            deliv_pct = round(float(d_rec["delivery_pct"]), 2)
            deliv_qty = int(d_rec["deliverable_quantity"]) if d_rec.get("deliverable_quantity") is not None else None
            valid_deliv_cnt += 1
            deliv_vals.append(deliv_pct)
            prior_deliv_vals = [
                float(deliv_by_date[ordered[j]["trade_date"]]["delivery_pct"])
                for j in range(max(0, idx - 20), idx)
                if ordered[j]["trade_date"] in deliv_by_date
                and deliv_by_date[ordered[j]["trade_date"]].get("delivery_pct") is not None
            ]
            own_med = round(float(statistics.median(prior_deliv_vals)), 2) if prior_deliv_vals else None
            deliv_exp = round(deliv_pct / own_med, 2) if (own_med and own_med > 0) else None
        else:
            deliv_status = "NOT_EVALUABLE"
            deliv_pct = None
            deliv_qty = None
            own_med = None
            deliv_exp = None

        if pct_chg is not None:
            if pct_chg > 0.05:
                up_days += 1
                up_rets.append(pct_chg)
                if rel_vol is not None:
                    up_rvols.append(rel_vol)
                if deliv_pct is not None:
                    up_delivs.append(deliv_pct)
            elif pct_chg < -0.05:
                down_days += 1
                down_rets.append(pct_chg)
                if rel_vol is not None:
                    down_rvols.append(rel_vol)
                if deliv_pct is not None:
                    down_delivs.append(deliv_pct)
            else:
                flat_days += 1

            if rel_vol is not None:
                corr_rets_v.append(pct_chg)
                corr_rvols.append(rel_vol)
            if deliv_pct is not None:
                corr_rets_d.append(pct_chg)
                corr_delivs.append(deliv_pct)

        day_evs = events_by_date.get(td_iso, [])
        if day_evs:
            event_sessions.append(
                {
                    "trade_date": td_iso,
                    "day_of_week": dow,
                    "pct_change": pct_chg,
                    "relative_volume": rel_vol,
                    "events": day_evs[:3],
                }
            )

        is_up = (pct_chg is not None and pct_chg > 0) or (pct_chg is None and c_p >= o_p)
        is_down = pct_chg is not None and pct_chg < 0
        if rel_vol is not None and rel_vol >= 1.5 and is_up:
            if deliv_exp is not None and deliv_exp >= 1.0:
                interp = f"High-volume advance ({rel_vol:.2f}x) with strong delivery ({deliv_pct:.1f}% vs {own_med:.1f}% med)"
            elif deliv_status == "NOT_EVALUABLE":
                interp = f"High-volume advance ({rel_vol:.2f}x); delivery NOT_EVALUABLE"
            else:
                interp = f"High-volume advance ({rel_vol:.2f}x) with softer delivery ({deliv_exp:.2f}x med)" if deliv_exp else f"High-volume advance ({rel_vol:.2f}x)"
        elif rel_vol is not None and rel_vol >= 1.5 and is_down:
            interp = f"Heavy-volume decline ({rel_vol:.2f}x avg) — distribution/supply pressure"
        elif is_up:
            interp = (f"Advance on {rel_vol:.2f}x vol" if rel_vol is not None else "Advance") + (
                "" if deliv_pct is None else f" · deliv {deliv_pct:.1f}%"
            )
        elif is_down:
            interp = (f"Pullback on {rel_vol:.2f}x vol" if rel_vol is not None else "Decline") + (
                "" if deliv_pct is None else f" · deliv {deliv_pct:.1f}%"
            )
        else:
            interp = "Flat consolidation"

        rows.append(
            {
                "trade_date": td_iso,
                "day_of_week": dow,
                "open": round(o_p, 2),
                "high": round(h_p, 2),
                "low": round(l_p, 2),
                "close": round(c_p, 2),
                "abs_change": abs_chg,
                "pct_change": pct_chg,
                "cum_return_from_start_pct": cum_ret,
                "volume": vol,
                "prior_20d_avg_volume": prior_20_avg_vol,
                "relative_volume": rel_vol,
                "turnover_inr": round(turnover, 2),
                "deliverable_quantity": deliv_qty,
                "delivery_pct": deliv_pct,
                "own_20d_delivery_median_pct": own_med,
                "delivery_expansion_ratio": deliv_exp,
                "delivery_status": deliv_status,
                "events_on_date": day_evs[:3],
                "interpretation": interp,
            }
        )

    recent_bars = ordered[window_start:]
    comp_10d = (
        round(((ordered[-1]["close"] / base_close) - 1.0) * 100.0, 2)
        if base_close > 0
        else None
    )
    comp_5d = (
        round(((ordered[-1]["close"] / ordered[-6]["close"]) - 1.0) * 100.0, 2)
        if len(ordered) >= 6 and ordered[-6]["close"] > 0
        else None
    )
    high_10d = round(max(float(b["high"]) for b in recent_bars), 2)
    low_10d = round(min(float(b["low"]) for b in recent_bars), 2)
    range_10d_pct = round(((high_10d - low_10d) / low_10d) * 100.0, 2) if low_10d > 0 else None
    tot_vol_10d = sum(r["volume"] for r in rows)
    avg_vol_10d = int(round(tot_vol_10d / max(len(rows), 1)))
    avg_rvol_10d = round(sum(rel_vols) / len(rel_vols), 2) if rel_vols else None
    avg_deliv_10d = round(sum(deliv_vals) / len(deliv_vals), 2) if deliv_vals else None

    nifty_ord = sorted([b for b in (nifty_bars or []) if b["trade_date"] <= trade_date], key=lambda x: x["trade_date"])
    nifty_10d_pct = (
        round(((nifty_ord[-1]["close"] / nifty_ord[-(n_win + 1)]["close"]) - 1.0) * 100.0, 2)
        if len(nifty_ord) >= n_win + 1 and nifty_ord[-(n_win + 1)]["close"] > 0
        else None
    )
    rs_nifty_10d_pp = (
        round(comp_10d - nifty_10d_pct, 2) if (comp_10d is not None and nifty_10d_pct is not None) else None
    )

    # Correlation & behavioural insight synthesis (strictly deterministic from observed 10 sessions!)
    pv_corr = _pearson_corr(corr_rets_v, corr_rvols)
    pd_corr = _pearson_corr(corr_rets_d, corr_delivs)
    up_avg_rv = round(sum(up_rvols) / len(up_rvols), 2) if up_rvols else None
    dn_avg_rv = round(sum(down_rvols) / len(down_rvols), 2) if down_rvols else None
    up_avg_dl = round(sum(up_delivs) / len(up_delivs), 1) if up_delivs else None
    dn_avg_dl = round(sum(down_delivs) / len(down_delivs), 1) if down_delivs else None
    avg_up_ret = round(sum(up_rets) / len(up_rets), 2) if up_rets else None
    avg_dn_ret = round(sum(down_rets) / len(down_rets), 2) if down_rets else None

    valid_ret_rows = [r for r in rows if r["pct_change"] is not None]
    best_row = max(valid_ret_rows, key=lambda r: r["pct_change"]) if valid_ret_rows else None
    worst_row = min(valid_ret_rows, key=lambda r: r["pct_change"]) if valid_ret_rows else None
    max_vol_row = max(rows, key=lambda r: r["relative_volume"] or 0.0) if rows else None

    if pv_corr is not None and pv_corr >= 0.35 and (up_avg_rv or 0) > (dn_avg_rv or 0):
        pv_relation = "ACCUMULATION_BACKED"
    elif pv_corr is not None and pv_corr <= -0.35 and (dn_avg_rv or 0) > (up_avg_rv or 0):
        pv_relation = "DISTRIBUTION_RISK"
    elif (comp_10d or 0) > 2.0 and (avg_rvol_10d or 1.0) < 0.85:
        pv_relation = "LOW_VOLUME_DRIFT"
    else:
        pv_relation = "MIXED_NO_STRONG_LINK"

    # Determine practical risk stance & plain-English explanation
    high_vol_down = sum(1 for r in rows if (r["pct_change"] or 0) < -0.5 and (r["relative_volume"] or 0) >= 1.5)
    high_vol_up = sum(1 for r in rows if (r["pct_change"] or 0) > 0.5 and (r["relative_volume"] or 0) >= 1.5)
    last_row = rows[-1]

    if (comp_10d or 0) >= 8.0 or ((last_row.get("pct_change") or 0) >= 3.5 and (last_row.get("relative_volume") or 0) >= 2.0):
        stance = "EXTENDED_NO_CHASE"
        headline = f"Sharp 2-week expansion ({comp_10d:+.2f}%) — strong participation, but short-term extended."
        practical_take = (
            "Avoid chasing immediately after a steep 2-week/single-day surge (historical Track A/D/E evidence shows "
            "chasing extended 5D breakouts mean-reverts after costs). Wait for tight multi-day consolidation or a clean low-risk base."
        )
    elif pv_relation == "DISTRIBUTION_RISK" or (high_vol_down >= 2 and (comp_10d or 0) < 0):
        stance = "DISTRIBUTION_CAUTION"
        headline = f"2-week pullback ({comp_10d:+.2f}%) with heavier volume on red days (r={pv_corr})."
        practical_take = (
            "Stay away on the long side for now — sellers are showing up on heavier volume than buyers. "
            "Wait until volume dries up on down days and demand reclaims key levels."
        )
    elif event_sessions and any(abs(es.get("pct_change") or 0) >= 2.5 for es in event_sessions):
        stance = "EVENT_VOLATILITY_CAUTION"
        headline = f"Event-driven 2-week swing ({comp_10d:+.2f}%) linked to {len(event_sessions)} official NSE event session(s)."
        practical_take = (
            "Recent price spikes coincided with official corporate filings. Inspect Tab 6 (Historical Event Reactions) "
            "to see whether this stock historically drifts further or fades over T+1..T+5 after this event type."
        )
    elif pv_relation == "ACCUMULATION_BACKED" and (comp_10d or 0) > 0:
        stance = "CONSTRUCTIVE_WATCH"
        headline = f"Constructive 2-week accumulation ({comp_10d:+.2f}%) backed by higher up-day volume (r={pv_corr:+.2f})."
        practical_take = (
            "Demand exceeded supply over the past 10 sessions without extreme vertical exhaustion. "
            "Keep on watchlist and verify structural stop <= 2.5% and clean corporate calendar before any paper plan."
        )
    else:
        stance = "NEUTRAL_RANGE"
        headline = f"Mixed 2-week action ({comp_10d:+.2f}% across {up_days} up / {down_days} down days)."
        practical_take = (
            "No decisive price-volume imbalance over the last 10 business days. Stay patient — wait for clear relative-strength "
            "expansion backed by both above-average volume and delivery."
        )

    why_parts: list[str] = []
    if comp_10d is not None:
        rs_txt = f" ({rs_nifty_10d_pp:+.2f}pp vs Nifty 50's {nifty_10d_pct:+.2f}%)" if (rs_nifty_10d_pp is not None and nifty_10d_pct is not None) else ""
        why_parts.append(
            f"Over the last {len(rows)} NSE business days, the stock moved {comp_10d:+.2f}%{rs_txt} across {up_days} green, {down_days} red, and {flat_days} flat sessions (range {low_10d:.2f}–{high_10d:.2f})."
        )
    if pv_corr is not None and up_avg_rv is not None and dn_avg_rv is not None:
        why_parts.append(
            f"Price–Volume correlation is r = {pv_corr:+.2f} (up days averaged {up_avg_rv:.2f}x volume vs down days {dn_avg_rv:.2f}x; {high_vol_up} high-vol advances vs {high_vol_down} high-vol declines)."
        )
    if up_avg_dl is not None and dn_avg_dl is not None:
        deliv_dir = "higher on green days (cash buying support)" if up_avg_dl >= dn_avg_dl + 2.0 else (
            "higher on red days (cash supply / delivery selling)" if dn_avg_dl >= up_avg_dl + 2.0 else "balanced across up and down sessions"
        )
        why_parts.append(
            f"Delivery participation averaged {avg_deliv_10d:.1f}% overall ({up_avg_dl:.1f}% on up days vs {dn_avg_dl:.1f}% on down days — {deliv_dir}, r = {pd_corr if pd_corr is not None else 'N/A'})."
        )

    if event_sessions:
        ev_desc = "; ".join(
            f"{es['trade_date']} ({es['day_of_week']}, "
            + (f"{es['pct_change']:+.2f}%" if es["pct_change"] is not None else "—")
            + f"): {es['events'][0]['headline'][:75]}"
            for es in event_sessions[:3]
        )
        ev_linkage = f"{len(event_sessions)} session(s) had official NSE filings/events in the last 2 weeks — {ev_desc}."
        why_parts.append(ev_linkage)
    else:
        ev_linkage = "No official NSE corporate filings/events recorded inside these 10 business days — moves were primarily technical / sector-flow driven."
        why_parts.append(ev_linkage)

    takeaways: list[str] = []
    if best_row and worst_row:
        takeaways.append(
            f"Best session: {best_row['trade_date']} ({best_row['day_of_week']}) {best_row['pct_change']:+.2f}% on {best_row['relative_volume'] or '—'}x vol · Worst: {worst_row['trade_date']} ({worst_row['day_of_week']}) {worst_row['pct_change']:+.2f}% on {worst_row['relative_volume'] or '—'}x vol."
        )
    if max_vol_row and max_vol_row.get("relative_volume"):
        takeaways.append(
            f"Peak volume activity occurred on {max_vol_row['trade_date']} ({max_vol_row['day_of_week']}): {max_vol_row['volume']:,} shares ({max_vol_row['relative_volume']:.2f}x 20D avg, {max_vol_row['pct_change']:+.2f}% close)."
            if max_vol_row.get("pct_change") is not None
            else f"Peak volume activity occurred on {max_vol_row['trade_date']} ({max_vol_row['day_of_week']}): {max_vol_row['volume']:,} shares ({max_vol_row['relative_volume']:.2f}x 20D avg)."
        )
    if avg_up_ret is not None and avg_dn_ret is not None:
        takeaways.append(
            f"Asymmetry: average green day gained +{avg_up_ret:.2f}% vs average red day lost {avg_dn_ret:.2f}%."
        )
    takeaways.append(f"Practical Take: {practical_take}")

    return {
        "sessions_evaluated": len(rows),
        "window_label": f"Last 2 Weeks ({len(rows)} NSE Business Days)",
        "rows": rows,
        "summary": {
            "compounded_10d_return_pct": comp_10d,
            "compounded_5d_return_pct": comp_5d,
            "high_10d": high_10d,
            "low_10d": low_10d,
            "range_10d_pct": range_10d_pct,
            "cumulative_10d_volume": tot_vol_10d,
            "avg_daily_volume_10d": avg_vol_10d,
            "avg_relative_volume_10d": avg_rvol_10d,
            "avg_delivery_pct_10d": avg_deliv_10d,
            "valid_delivery_days": f"{valid_deliv_cnt}/{len(rows)}",
            "nifty_10d_return_pct": nifty_10d_pct,
            "rs_vs_nifty_10d_pp": rs_nifty_10d_pp,
            "up_days": up_days,
            "down_days": down_days,
            "flat_days": flat_days,
        },
        "insight": {
            "risk_stance": stance,
            "headline": headline,
            "why_its_happening": " ".join(why_parts),
            "practical_take": practical_take,
            "price_volume_corr_r": pv_corr,
            "price_volume_relation": pv_relation,
            "price_delivery_corr_r": pd_corr,
            "up_day_avg_rvol": up_avg_rv,
            "down_day_avg_rvol": dn_avg_rv,
            "up_day_avg_delivery_pct": up_avg_dl,
            "down_day_avg_delivery_pct": dn_avg_dl,
            "event_sessions_count": len(event_sessions),
            "event_catalyst_linkage": ev_linkage,
            "key_takeaways": takeaways,
        },
        "institutional_identity_disclaimer": (
            "Exchange delivery percentage and volume expansion confirm cash-market participation only; "
            "institutional buyer identity is never inferred."
        ),
    }


def _level_touches(bars: list[dict[str, Any]], level_price: float, tol_pct: float = 0.005) -> tuple[int, str | None]:
    if level_price <= 0 or not bars:
        return 0, None
    lo_b = level_price * (1.0 - tol_pct)
    hi_b = level_price * (1.0 + tol_pct)
    touches = [b for b in bars if float(b["low"]) <= hi_b and float(b["high"]) >= lo_b]
    if not touches:
        return 0, None
    return len(touches), touches[-1]["trade_date"].isoformat()


def build_support_resistance_context(
    bars: list[dict[str, Any]],
    intraday_bars: list[dict[str, Any]] | None,
    active_breakout_ref: float | None,
    active_breakout_type: str | None,
    trade_date: date,
) -> dict[str, Any]:
    """Key reference levels & volume profile strictly tagged CONTEXT_ONLY."""
    ordered = sorted([b for b in bars if b["trade_date"] <= trade_date], key=lambda x: x["trade_date"])
    if len(ordered) < 2:
        return {
            "usage_policy": "CONTEXT_ONLY",
            "standalone_signal_permitted": False,
            "disclaimer": "CONTEXT_ONLY: Approximate structural reference levels only — NOT standalone buy/sell triggers.",
            "volume_profile_basis": "INSUFFICIENT_HISTORY",
            "levels": [],
            "intraday_15m_volume_profile": None,
        }

    prior = ordered[:-1]
    last_close = float(ordered[-1]["close"])
    levels: list[dict[str, Any]] = []

    def _add_level(label: str, role: str, price: float | None, origin_d: str | None, status: str = "AVAILABLE") -> None:
        if price is None or price <= 0:
            levels.append({
                "label": label,
                "role": role,
                "price": None,
                "origin_date": None,
                "last_touch_date": None,
                "touch_count": 0,
                "distance_pct": None,
                "status": status,
            })
            return
        t_cnt, last_t = _level_touches(ordered[-120:], price)
        levels.append({
            "label": label,
            "role": role,
            "price": round(float(price), 2),
            "origin_date": origin_d,
            "last_touch_date": last_t or origin_d,
            "touch_count": t_cnt,
            "distance_pct": round(((float(price) - last_close) / last_close) * 100.0, 2) if last_close > 0 else None,
            "status": status,
        })

    prev = prior[-1]
    _add_level("Previous Session High", "RESISTANCE", prev["high"], prev["trade_date"].isoformat())
    _add_level("Previous Session Low", "SUPPORT", prev["low"], prev["trade_date"].isoformat())

    for n_sess, label_pfx in ((5, "5D"), (10, "10D"), (20, "20D"), (50, "50D")):
        if len(prior) >= n_sess:
            slc = prior[-n_sess:]
            hi_b = max(slc, key=lambda x: float(x["high"]))
            lo_b = min(slc, key=lambda x: float(x["low"]))
            _add_level(f"Prior {label_pfx} High", "RESISTANCE", hi_b["high"], hi_b["trade_date"].isoformat())
            _add_level(f"Prior {label_pfx} Low", "SUPPORT", lo_b["low"], lo_b["trade_date"].isoformat())

    if len(prior) >= 252:
        slc252 = prior[-252:]
        hi252 = max(slc252, key=lambda x: float(x["high"]))
        lo252 = min(slc252, key=lambda x: float(x["low"]))
        _add_level("Prior 252D (52W) High", "RESISTANCE", hi252["high"], hi252["trade_date"].isoformat())
        _add_level("Prior 252D (52W) Low", "SUPPORT", lo252["low"], lo252["trade_date"].isoformat())
    else:
        _add_level("Prior 252D (52W) High", "RESISTANCE", None, None, status=f"INSUFFICIENT_HISTORY ({len(ordered)}/253)")

    if active_breakout_ref is not None:
        ref_b = next((b for b in reversed(prior) if abs(float(b["high"]) - active_breakout_ref) < 1e-3), prior[-1])
        _add_level(
            f"Active Breakout Reference ({active_breakout_type or 'PRIOR_HIGH'})",
            "BREAKOUT_REF",
            active_breakout_ref,
            ref_b["trade_date"].isoformat(),
        )

    # Next overhead resistance strictly above current close
    overhead_candidates: list[tuple[float, str]] = []
    for slc_len in (50, 120, 252):
        if len(prior) >= slc_len:
            slc = prior[-slc_len:]
            mx = max(slc, key=lambda x: float(x["high"]))
            if float(mx["high"]) > last_close * 1.002:
                overhead_candidates.append((float(mx["high"]), mx["trade_date"].isoformat()))
    if overhead_candidates:
        overhead_candidates.sort(key=lambda x: x[0])
        _add_level("Next Overhead Reference", "OVERHEAD_REF", overhead_candidates[0][0], overhead_candidates[0][1])

    # Honest volume profile basis: genuine 15m intraday vs daily bar proxy
    cutoff_utc_ist = datetime.combine(trade_date, REGULAR_CLOSE_IST, tzinfo=IST)
    valid_15m = []
    for ib in (intraday_bars or []):
        ts = _to_ist(ib.get("bar_start"))
        if ts is not None and ts <= cutoff_utc_ist:
            valid_15m.append((ts, ib))
    valid_15m.sort(key=lambda x: x[0])

    intraday_vp = None
    if len(valid_15m) >= 25:
        p_min = min(float(b["low"]) for _, b in valid_15m)
        p_max = max(float(b["high"]) for _, b in valid_15m)
        tot_v = sum(max(0, int(b.get("volume") or 0)) for _, b in valid_15m)
        if p_max > p_min and tot_v > 0:
            nb = 20
            step = (p_max - p_min) / nb
            bins = [0.0] * nb
            for _, b in valid_15m:
                tp = (float(b["high"]) + float(b["low"]) + float(b["close"])) / 3.0
                bi = min(nb - 1, max(0, int((tp - p_min) / step)))
                bins[bi] += max(0, int(b.get("volume") or 0))
            poc_i = max(range(nb), key=lambda k: bins[k])
            poc_p = round(p_min + (poc_i + 0.5) * step, 2)
            target_v = sum(bins) * 0.70
            acc = bins[poc_i]
            lo_i = hi_i = poc_i
            while acc < target_v and (lo_i > 0 or hi_i < nb - 1):
                up_v = bins[hi_i + 1] if hi_i + 1 < nb else -1.0
                dn_v = bins[lo_i - 1] if lo_i - 1 >= 0 else -1.0
                if up_v >= dn_v and hi_i + 1 < nb:
                    hi_i += 1
                    acc += bins[hi_i]
                elif lo_i - 1 >= 0:
                    lo_i -= 1
                    acc += bins[lo_i]
                else:
                    break
            vp_basis = "INTRADAY_15M_VOLUME_PROFILE"
            intraday_vp = {
                "basis": vp_basis,
                "bars_used": len(valid_15m),
                "from_ist": valid_15m[0][0].isoformat(),
                "to_ist": valid_15m[-1][0].isoformat(),
                "poc": poc_p,
                "vah": round(p_min + (hi_i + 1) * step, 2),
                "val": round(p_min + lo_i * step, 2),
            }
        else:
            vp_basis = "DAILY_BAR_ZONE_VOLUME_PROXY"
    else:
        vp_basis = "DAILY_BAR_ZONE_VOLUME_PROXY"

    return {
        "usage_policy": "CONTEXT_ONLY",
        "standalone_signal_permitted": False,
        "disclaimer": (
            "CONTEXT_ONLY: Key price zones provide structural context and target headroom awareness ONLY. "
            "Support/resistance levels never trigger standalone entries or score bonuses."
        ),
        "volume_profile_basis": vp_basis,
        "levels": levels,
        "intraday_15m_volume_profile": intraday_vp,
    }


def detect_breakout_patterns(
    bars: list[dict[str, Any]],
    intraday_bars: list[dict[str, Any]] | None,
    features: dict[str, Any],
    trade_date: date,
) -> dict[str, Any]:
    """Deterministic structural & breakout pattern detector. ZERO candlestick shapes."""
    ordered = sorted([b for b in bars if b["trade_date"] <= trade_date], key=lambda x: x["trade_date"])
    bk = features.get("breakout") or {}
    ma = features.get("moving_averages") or {}
    vol = features.get("volume") or {}
    deliv = features.get("delivery") or {}
    n = len(ordered)

    detected: list[dict[str, Any]] = []
    if n < 6:
        return {
            "primary_pattern": "INSUFFICIENT_HISTORY",
            "secondary_patterns": [],
            "detected_patterns": [],
            "candlestick_patterns_disabled": True,
            "candlestick_policy": "ZERO candlestick shape labels permitted by strategy policy.",
            "failed_breakout_invalidation": {"detected": False, "long_invalidation_only": True, "short_signal": False, "reason": None},
            "evidence_completeness_score": 0.0,
            "evidence_completeness_disclaimer": "Evidence-completeness measures confirmation depth — NOT a calibrated win probability.",
        }

    prior = ordered[:-1]
    last_close = float(ordered[-1]["close"])

    # 1. HISTORY_ATH (All-Time High within available history >= 200d)
    if n >= 200:
        hist_max = max(float(b["high"]) for b in prior)
        if last_close >= hist_max * 1.001:
            detected.append({
                "pattern_code": "HISTORY_ATH",
                "timeframe": "Daily",
                "reference_level": round(hist_max, 2),
                "description": f"Closed above full available historical high ₹{hist_max:.2f}.",
            })

    # 2. HIGH_52W / HIGH_50D / HIGH_20D / RANGE_5_20D from features
    for code, ref_k in (
        ("HIGH_52W", "prior_52w_high"),
        ("HIGH_50D", "prior_50d_high"),
        ("HIGH_20D", "prior_20d_high"),
        ("RANGE_5_20D", "prior_range_high"),
    ):
        if code in (bk.get("qualifying_breakouts") or []):
            detected.append({
                "pattern_code": code,
                "timeframe": "Daily",
                "reference_level": bk.get(ref_k),
                "description": f"Confirmed daily close breakout above {code} reference ₹{bk.get(ref_k)}.",
            })

    # 3. PREV_WEEK_HIGH (completed prior ISO week's high)
    cur_iso = trade_date.isocalendar()[:2]
    prev_week_bars = [b for b in prior if b["trade_date"].isocalendar()[:2] < cur_iso]
    if prev_week_bars:
        last_prev_iso = prev_week_bars[-1]["trade_date"].isocalendar()[:2]
        pw_bars = [b for b in prev_week_bars if b["trade_date"].isocalendar()[:2] == last_prev_iso]
        if pw_bars:
            pw_high = max(float(b["high"]) for b in pw_bars)
            if last_close >= pw_high * 1.001:
                detected.append({
                    "pattern_code": "PREV_WEEK_HIGH",
                    "timeframe": "Weekly/Daily",
                    "reference_level": round(pw_high, 2),
                    "description": f"Daily close cleared prior completed ISO week high ₹{pw_high:.2f}.",
                })

    # 4. BULL_FLAG_STRUCTURAL (prior 10-20D impulse >= 8%, tight 3-8D flag <= 7%, close above rising 20 EMA breaking flag high)
    if n >= 26 and ma.get("close_above_ema20") and ma.get("ema20_rising"):
        impulse_window = ordered[-25:-6]
        flag_window = ordered[-6:-1]
        if impulse_window and flag_window:
            imp_low = min(float(b["low"]) for b in impulse_window)
            imp_high = max(float(b["high"]) for b in impulse_window)
            imp_gain = ((imp_high - imp_low) / imp_low) * 100.0 if imp_low > 0 else 0.0
            flag_high = max(float(b["high"]) for b in flag_window)
            flag_low = min(float(b["low"]) for b in flag_window)
            flag_depth = ((flag_high - flag_low) / flag_high) * 100.0 if flag_high > 0 else 100.0
            if imp_gain >= 8.0 and flag_depth <= 7.0 and last_close > flag_high:
                detected.append({
                    "pattern_code": "BULL_FLAG_STRUCTURAL",
                    "timeframe": "Daily",
                    "reference_level": round(flag_high, 2),
                    "description": f"Prior {imp_gain:.1f}% impulse consolidated into tight {flag_depth:.1f}% 5-session flag and broke flag high ₹{flag_high:.2f}.",
                })

    # 5. CUP_AND_HANDLE_STRUCTURAL (40-100D rounded base depth 10-35%, tight 5-15D handle near upper third, breakout)
    if n >= 55:
        cup_window = ordered[-95:-10] if n >= 95 else ordered[:-10]
        handle_window = ordered[-10:-1]
        if len(cup_window) >= 30 and handle_window:
            left_peak = max(float(b["high"]) for b in cup_window[: len(cup_window) // 2])
            cup_low = min(float(b["low"]) for b in cup_window)
            right_rim = max(float(b["high"]) for b in cup_window[len(cup_window) // 2 :])
            cup_depth_pct = ((left_peak - cup_low) / left_peak) * 100.0 if left_peak > 0 else 0.0
            handle_high = max(float(b["high"]) for b in handle_window)
            handle_low = min(float(b["low"]) for b in handle_window)
            handle_depth_pct = ((handle_high - handle_low) / handle_high) * 100.0 if handle_high > 0 else 100.0
            upper_third_floor = cup_low + 0.65 * (left_peak - cup_low)
            if (
                10.0 <= cup_depth_pct <= 35.0
                and right_rim >= left_peak * 0.94
                and handle_low >= upper_third_floor
                and handle_depth_pct <= 8.0
                and last_close > handle_high
            ):
                detected.append({
                    "pattern_code": "CUP_AND_HANDLE_STRUCTURAL",
                    "timeframe": "Daily",
                    "reference_level": round(handle_high, 2),
                    "description": f"Rounded {cup_depth_pct:.1f}% base with tight {handle_depth_pct:.1f}% handle breakout above ₹{handle_high:.2f}.",
                })

    # 6. ORB_15M on target trade_date when genuine 15m intraday bars exist
    session_15m = [
        b for b in (intraday_bars or [])
        if (_to_ist(b.get("bar_start")) is not None and _to_ist(b.get("bar_start")).date() == trade_date)  # type: ignore[union-attr]
    ]
    orb_res = None
    if session_15m and bk.get("active_breakout_ref"):
        orb_res = evaluate_intraday_orb_confirmation(
            session_15m,
            breakout_level=float(bk["active_breakout_ref"]),
            prior_close=float(ordered[-2]["close"]),
        )
        if orb_res.get("triggered"):
            detected.append({
                "pattern_code": "ORB_15M",
                "timeframe": "15-Minute",
                "reference_level": orb_res.get("entry_trigger"),
                "description": (
                    f"15m ORB+VWAP continuation triggered at {orb_res.get('trigger_time_ist')} "
                    f"(ORH ₹{orb_res.get('orb_high')}, VWAP ₹{orb_res.get('vwap_at_trigger')})."
                ),
            })

    failed_bk = bool(bk.get("failed_breakout_detected"))
    failed_reason = (
        "Price spiked above prior 20D resistance or broke out recently and closed back below breakout reference — LONG INVALIDATION ONLY (never a short signal)."
        if failed_bk
        else None
    )

    codes = [d["pattern_code"] for d in detected]
    priority = [
        "HISTORY_ATH",
        "HIGH_52W",
        "CUP_AND_HANDLE_STRUCTURAL",
        "HIGH_50D",
        "BULL_FLAG_STRUCTURAL",
        "HIGH_20D",
        "RANGE_5_20D",
        "PREV_WEEK_HIGH",
        "ORB_15M",
    ]
    ordered_codes = [c for c in priority if c in codes]
    if ordered_codes:
        primary = ordered_codes[0]
        secondary = [c for c in ordered_codes[1:]]
    elif failed_bk:
        primary = "FAILED_BREAKOUT_INVALIDATION"
        secondary = []
    elif bk.get("is_pre_breakout"):
        primary = "PRE_BREAKOUT_CONSOLIDATION"
        secondary = []
    else:
        primary = "NO_CONFIRMED_PATTERN"
        secondary = []

    # Evidence completeness score (structural confirmation depth, NOT win probability!)
    ev_pts = 0.0
    if n >= 200:
        ev_pts += 25.0
    if bk.get("is_confirmed_breakout"):
        ev_pts += 25.0
    if (vol.get("volume_ratio_20d") or 0.0) >= 1.5:
        ev_pts += 20.0
    if deliv.get("available"):
        ev_pts += 15.0
    if ma.get("close_above_ema20") and ma.get("ema20_rising"):
        ev_pts += 10.0
    if session_15m:
        ev_pts += 5.0

    return {
        "primary_pattern": primary,
        "secondary_patterns": secondary,
        "detected_patterns": detected,
        "candlestick_patterns_disabled": True,
        "candlestick_policy": "ZERO candlestick pattern shapes permitted (strictly quantitative price/range/breakout geometry).",
        "failed_breakout_invalidation": {
            "detected": failed_bk,
            "long_invalidation_only": True,
            "short_signal": False,
            "reason": failed_reason,
        },
        "orb_15m_evaluation": orb_res,
        "evidence_completeness_score": round(ev_pts, 1),
        "evidence_completeness_disclaimer": (
            "Evidence-completeness score reflects data & structural confirmation depth ONLY — NEVER a win probability."
        ),
    }


def build_multi_timeframe_analysis(
    bars: list[dict[str, Any]],
    intraday_bars: list[dict[str, Any]] | None,
    features: dict[str, Any],
    pattern_result: dict[str, Any],
    trade_date: date,
) -> dict[str, Any]:
    """Zero-lookahead Weekly -> Daily -> 1-Hour -> 15-Minute multi-timeframe alignment."""
    ordered = sorted([b for b in bars if b["trade_date"] <= trade_date], key=lambda x: x["trade_date"])
    ma = features.get("moving_averages") or {}
    bk = features.get("breakout") or {}
    vol = features.get("volume") or {}
    rs = features.get("relative_strength") or {}

    # 1. WEEKLY (Macro Trend Context)
    weekly_buckets: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for b in ordered:
        iso = b["trade_date"].isocalendar()
        weekly_buckets.setdefault((int(iso[0]), int(iso[1])), []).append(b)
    weekly_bars = []
    for key in sorted(weekly_buckets.keys()):
        grp = weekly_buckets[key]
        weekly_bars.append({
            "week_end": grp[-1]["trade_date"].isoformat(),
            "open": float(grp[0]["open"]),
            "high": max(float(x["high"]) for x in grp),
            "low": min(float(x["low"]) for x in grp),
            "close": float(grp[-1]["close"]),
            "volume": sum(int(x.get("volume") or 0) for x in grp),
        })

    if len(weekly_bars) >= 10:
        w_closes = [w["close"] for w in weekly_bars]
        w_ema10 = _ema_series(w_closes, 10)
        w_ema20 = _ema_series(w_closes, 20)
        w_last = w_closes[-1]
        we10 = round(w_ema10[-1], 2) if w_ema10[-1] is not None else None
        we20 = round(w_ema20[-1], 2) if w_ema20[-1] is not None else None
        w_hh = len(weekly_bars) >= 4 and max(w["high"] for w in weekly_bars[-2:]) > max(w["high"] for w in weekly_bars[-4:-2])
        w_hl = len(weekly_bars) >= 4 and min(w["low"] for w in weekly_bars[-2:]) > min(w["low"] for w in weekly_bars[-4:-2])
        w_up = (we10 is not None and w_last > we10) and (we20 is None or w_last > we20)
        weekly_tf = {
            "timeframe": "WEEKLY",
            "role": "MACRO_TREND_CONTEXT",
            "status": "BULLISH" if w_up else ("NEUTRAL" if (we10 and w_last > we10) else "BEARISH_OR_CONSOLIDATING"),
            "weeks_available": len(weekly_bars),
            "last_weekly_close": round(w_last, 2),
            "weekly_ema_10": we10,
            "weekly_ema_20": we20,
            "weekly_hh_hl": bool(w_hh and w_hl),
            "summary": (
                f"Weekly close ₹{w_last:.2f} > 10W EMA ₹{we10:.2f}" if (we10 and w_last > we10)
                else f"Weekly close ₹{w_last:.2f} below 10W EMA ({we10})"
            ),
        }
    else:
        weekly_tf = {
            "timeframe": "WEEKLY",
            "role": "MACRO_TREND_CONTEXT",
            "status": "INSUFFICIENT_HISTORY",
            "weeks_available": len(weekly_bars),
            "summary": f"Only {len(weekly_bars)} weekly bars (<10 required).",
        }

    # 2. DAILY (Primary Stock Selection)
    daily_bullish = bool(
        ma.get("close_above_ema20")
        and ma.get("ema20_rising")
        and bk.get("is_confirmed_breakout")
    )
    daily_trend_up = bool(ma.get("close_above_ema20") and ma.get("ema20_rising"))
    daily_tf = {
        "timeframe": "DAILY",
        "role": "PRIMARY_STOCK_SELECTION",
        "status": "BULLISH_BREAKOUT" if daily_bullish else ("BULLISH_TREND_NO_BREAKOUT" if daily_trend_up else "BEARISH_OR_UNALIGNED"),
        "sessions_available": len(ordered),
        "close_above_ema20": bool(ma.get("close_above_ema20")),
        "ema20_rising": bool(ma.get("ema20_rising")),
        "close_above_ema50": bool(ma.get("close_above_ema50")),
        "is_confirmed_breakout": bool(bk.get("is_confirmed_breakout")),
        "best_breakout_type": bk.get("best_breakout_type"),
        "volume_ratio_20d": vol.get("volume_ratio_20d"),
        "rs_vs_nifty_5d_pct": round(rs["rs_vs_nifty_5d"] * 100.0, 2) if rs.get("rs_vs_nifty_5d") is not None else None,
        "summary": (
            f"Confirmed daily breakout ({bk.get('best_breakout_type')}) above rising 20 EMA."
            if daily_bullish else (
                "Uptrend above rising 20 EMA; awaiting daily breakout confirmation."
                if daily_trend_up else "Daily trend or 20 EMA alignment unconfirmed."
            )
        ),
    }

    # Filter genuine 15m bars strictly <= trade_date 15:30 IST (ZERO look-ahead!)
    cutoff_ist = datetime.combine(trade_date, REGULAR_CLOSE_IST, tzinfo=IST)
    valid_15m: list[tuple[datetime, dict[str, Any]]] = []
    for ib in (intraday_bars or []):
        ts = _to_ist(ib.get("bar_start"))
        if ts is not None and ts <= cutoff_ist:
            valid_15m.append((ts, ib))
    valid_15m.sort(key=lambda x: x[0])

    # 3. 1-HOUR (Aggregated from genuine 15m NSE intraday bars)
    hourly_map: dict[tuple[date, int], list[dict[str, Any]]] = {}
    for ts, ib in valid_15m:
        # NSE hourly window anchored at 09:15 IST -> minutes since 09:15 // 60
        mins = (ts.hour * 60 + ts.minute) - (9 * 60 + 15)
        bucket = max(0, mins // 60)
        hourly_map.setdefault((ts.date(), bucket), []).append(ib)
    hourly_bars = []
    for k in sorted(hourly_map.keys()):
        grp = hourly_map[k]
        hourly_bars.append({
            "session": k[0].isoformat(),
            "bucket": k[1],
            "open": float(grp[0]["open"]),
            "high": max(float(x["high"]) for x in grp),
            "low": min(float(x["low"]) for x in grp),
            "close": float(grp[-1]["close"]),
            "volume": sum(int(x.get("volume") or 0) for x in grp),
        })
    if len(hourly_bars) >= 6:
        h_closes = [h["close"] for h in hourly_bars]
        h_ema9 = _ema_series(h_closes, min(9, len(h_closes)))
        h_last = h_closes[-1]
        he9 = round(h_ema9[-1], 2) if h_ema9 and h_ema9[-1] is not None else None
        h_up = (he9 is not None and h_last >= he9) and (h_closes[-1] >= h_closes[-4])
        hourly_tf = {
            "timeframe": "1H",
            "role": "SETUP_VALIDATION_FROM_15M",
            "status": "BULLISH_STRUCTURE" if h_up else "CONSOLIDATING_OR_SOFT",
            "hourly_bars_used": len(hourly_bars),
            "latest_hour_close": round(h_last, 2),
            "hour_ema_9": he9,
            "summary": f"1H structure from {len(hourly_bars)} completed hourly buckets; latest ₹{h_last:.2f} vs 9-EMA {he9}.",
        }
    else:
        hourly_tf = {
            "timeframe": "1H",
            "role": "SETUP_VALIDATION_FROM_15M",
            "status": "INTRADAY_1H_UNAVAILABLE",
            "hourly_bars_used": len(hourly_bars),
            "summary": "Fewer than 6 completed 1H buckets available in persisted 15m intraday window.",
        }

    # 4. 15-MINUTE (ORB + Cumulative VWAP execution trigger check)
    sess_15m = [ib for ts, ib in valid_15m if ts.date() == trade_date]
    if sess_15m:
        sess_15m_sorted = sorted(sess_15m, key=lambda x: x["bar_start"])
        cum_pv = 0.0
        cum_vol = 0
        orb_bar = None
        for b in sess_15m_sorted:
            ts = _to_ist(b["bar_start"])
            assert ts is not None
            tp = (float(b["high"]) + float(b["low"]) + float(b["close"])) / 3.0
            v = max(0, int(b.get("volume") or 0))
            cum_pv += tp * v
            cum_vol += v
            if REGULAR_OPEN_IST <= ts.time() < ORB_15M_CLOSE_IST:
                orb_bar = b
        cum_vwap = round(cum_pv / cum_vol, 2) if cum_vol > 0 else None
        last_15m_close = round(float(sess_15m_sorted[-1]["close"]), 2)
        above_vwap = (cum_vwap is not None and last_15m_close >= cum_vwap)
        orb_eval = pattern_result.get("orb_15m_evaluation") or (
            evaluate_intraday_orb_confirmation(
                sess_15m_sorted,
                breakout_level=float(bk["active_breakout_ref"]),
                prior_close=float(ordered[-2]["close"]),
            )
            if (len(ordered) >= 2 and bk.get("active_breakout_ref"))
            else None
        )
        m15_tf = {
            "timeframe": "15M",
            "role": "INTRADAY_ORB_VWAP_EXECUTION",
            "status": (orb_eval or {}).get("status") or ("ABOVE_VWAP" if above_vwap else "BELOW_VWAP"),
            "bars_in_session": len(sess_15m_sorted),
            "orb_high": round(float(orb_bar["high"]), 2) if orb_bar else None,
            "orb_low": round(float(orb_bar["low"]), 2) if orb_bar else None,
            "cumulative_vwap": cum_vwap,
            "last_15m_close": last_15m_close,
            "close_above_vwap": above_vwap,
            "orb_triggered": bool((orb_eval or {}).get("triggered")),
            "summary": (
                f"{len(sess_15m_sorted)} 15m bars on {trade_date.isoformat()}; ORH={round(float(orb_bar['high']), 2) if orb_bar else '—'}, "
                f"cum-VWAP=₹{cum_vwap if cum_vwap is not None else '—'}, close {'above' if above_vwap else 'below'} VWAP."
            ),
        }
    else:
        m15_tf = {
            "timeframe": "15M",
            "role": "INTRADAY_ORB_VWAP_EXECUTION",
            "status": "INTRADAY_15M_UNAVAILABLE",
            "bars_in_session": 0,
            "orb_high": None,
            "orb_low": None,
            "cumulative_vwap": None,
            "orb_triggered": False,
            "summary": f"No 15m intraday bars stored for {trade_date.isoformat()} — EOD close analysis only; live next-session ORB required for execution.",
        }

    # Agreement, Maturity & Actionability Synthesis
    w_bull = weekly_tf["status"] == "BULLISH"
    if daily_bullish and w_bull:
        agreement = "ALIGNED_BULLISH"
    elif daily_bullish or (daily_trend_up and w_bull):
        agreement = "MIXED_CONFIRMATION"
    elif not daily_trend_up and not w_bull:
        agreement = "COUNTER_TREND"
    else:
        agreement = "UNCONFIRMED"

    dist = bk.get("distance_to_breakout_pct")
    if bk.get("failed_breakout_detected"):
        maturity = "INVALIDATED"
    elif daily_bullish and dist is not None and dist > 2.0:
        maturity = "EXTENDED_NO_CHASE"
    elif daily_bullish:
        maturity = "FRESH_BREAKOUT"
    elif bk.get("is_pre_breakout"):
        maturity = "PRE_BREAKOUT_COILING"
    else:
        maturity = "INACTIVE"

    if daily_bullish:
        inspect_next = "15M (Await next-session 09:15–09:30 ORH + VWAP confirmation before 14:30 IST)"
        origin_tf = "DAILY"
    elif bk.get("is_pre_breakout"):
        inspect_next = "DAILY (Wait for confirmed daily close above breakout reference with >=1.5x volume)"
        origin_tf = "DAILY_PRE_BREAKOUT"
    else:
        inspect_next = "DAILY (Wait for 20 EMA alignment & structural breakout setup)"
        origin_tf = "NONE"

    return {
        "trade_date": trade_date.isoformat(),
        "weekly": weekly_tf,
        "daily": daily_tf,
        "hourly_1h": hourly_tf,
        "intraday_15m": m15_tf,
        "signal_origin_timeframe": origin_tf,
        "timeframe_agreement": agreement,
        "setup_maturity": maturity,
        "inspect_next_timeframe": inspect_next,
        "execution_warning": "A daily breakout does not automatically imply an intraday entry.",
    }


def build_news_and_corporate_intelligence(
    trade_date: date,
    source_items: list[dict[str, Any]] | None,
    event_clusters: list[dict[str, Any]] | None,
    calendar_events: list[dict[str, Any]] | None,
    legacy_events: list[dict[str, Any]] | None,
    deals: list[dict[str, Any]] | None,
    verified_corp_feeds: list[str],
    missing_corp_feeds: list[str],
    feed_run_ids: dict[str, str],
) -> dict[str, Any]:
    """Strict point-in-time verified corporate disclosures, upcoming calendar, and honest source coverage."""
    cutoff_ist = datetime.combine(trade_date, time(23, 59, 59), tzinfo=IST)

    disclosures: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    for ev in (event_clusters or []):
        pub_ist = _to_ist(ev.get("published_at") or ev.get("occurred_at"))
        if pub_ist is not None and pub_ist > cutoff_ist:
            continue
        key = str(ev.get("headline") or "").strip()[:120].lower()
        if not key or key in seen_titles:
            continue
        seen_titles.add(key)
        disclosures.append({
            "headline": ev.get("headline"),
            "published_at_ist": pub_ist.isoformat() if pub_ist else None,
            "publisher": ev.get("source_code") or ev.get("publisher") or "NSE_OFFICIAL",
            "source_url": ev.get("source_url"),
            "source_tier": ev.get("source_tier") or "A1",
            "event_type": ev.get("event_type"),
            "sentiment": ev.get("direction") or "NEUTRAL",
            "materiality": ev.get("materiality") or "LOW",
            "impact_horizon": ev.get("impact_horizon") or "SHORT_TERM",
            "corroborated_by_primary": bool(ev.get("corroborated_by_primary", True)),
        })

    for item in (source_items or []):
        pub_ist = _to_ist(item.get("exchange_broadcast_at") or item.get("source_published_at") or item.get("ingested_at"))
        if pub_ist is not None and pub_ist > cutoff_ist:
            continue
        key = str(item.get("title") or "").strip()[:120].lower()
        if not key or key in seen_titles:
            continue
        seen_titles.add(key)
        disclosures.append({
            "headline": item.get("title"),
            "published_at_ist": pub_ist.isoformat() if pub_ist else None,
            "publisher": item.get("source_code"),
            "source_url": item.get("source_url"),
            "source_tier": item.get("source_tier") or "A1",
            "event_type": item.get("raw_category") or "CORPORATE_FILING",
            "sentiment": "NEUTRAL",
            "materiality": "UNCLASSIFIED_RAW",
            "impact_horizon": "1_TO_5_SESSIONS",
            "corroborated_by_primary": True,
        })

    for lev in (legacy_events or []):
        pub_ist = _to_ist(lev.get("announced_at") or lev.get("event_date"))
        if pub_ist is not None and pub_ist > cutoff_ist:
            continue
        key = str(lev.get("title") or "").strip()[:120].lower()
        if not key or key in seen_titles:
            continue
        seen_titles.add(key)
        disclosures.append({
            "headline": lev.get("title"),
            "published_at_ist": pub_ist.isoformat() if pub_ist else None,
            "publisher": lev.get("source_name") or "OFFICIAL_FEED",
            "source_url": lev.get("source_url"),
            "source_tier": "A1",
            "event_type": lev.get("event_type"),
            "sentiment": lev.get("sentiment") or "NEUTRAL",
            "materiality": lev.get("materiality") or "MEDIUM",
            "impact_horizon": "1_TO_5_SESSIONS",
            "corroborated_by_primary": True,
        })

    disclosures.sort(key=lambda x: x.get("published_at_ist") or "", reverse=True)

    upcoming_cal: list[dict[str, Any]] = []
    window_end = trade_date + timedelta(days=15)
    for cal in (calendar_events or []):
        sd = cal.get("scheduled_date")
        if isinstance(sd, str):
            sd = date.fromisoformat(sd[:10])
        if sd is None or sd < trade_date or sd > window_end:
            continue
        days_away = (sd - trade_date).days
        upcoming_cal.append({
            "event_type": cal.get("event_type"),
            "purpose": cal.get("purpose"),
            "scheduled_date": sd.isoformat(),
            "scheduled_time_ist": cal.get("scheduled_time_ist"),
            "effective_exposed_session": (
                cal["effective_exposed_session"].isoformat()
                if isinstance(cal.get("effective_exposed_session"), date)
                else cal.get("effective_exposed_session")
            ),
            "source_code": cal.get("source_code"),
            "source_url": cal.get("source_url"),
            "within_5_session_risk_window": days_away <= 7,
        })

    pt_deals = [
        d for d in (deals or [])
        if (date.fromisoformat(d["trade_date"][:10]) if isinstance(d.get("trade_date"), str) else d.get("trade_date")) <= trade_date
    ]

    all_corp_sources = (
        "NSE_ANNOUNCEMENTS",
        "NSE_BOARD_MEETINGS",
        "NSE_FINANCIAL_RESULTS",
        "NSE_CORPORATE_ACTIONS",
        "BSE_CORPORATE_FILINGS",
    )
    coverage_matrix = [
        {
            "source_code": src,
            "status": "COMPLETE" if src in verified_corp_feeds else "NOT_CONFIGURED",
            "fetch_run_id": feed_run_ids.get(src),
            "note": "Live official exchange feed verified" if src in verified_corp_feeds else (
                "External HTTP 403 WAF blocker — kept strictly NOT_CONFIGURED; never bypassed or faked."
                if src == "BSE_CORPORATE_FILINGS" else "Feed incomplete or unverified for session."
            ),
        }
        for src in all_corp_sources
    ]

    return {
        "point_in_time_cutoff_ist": cutoff_ist.isoformat(),
        "disclosures": disclosures[:15],
        "total_disclosures_in_window": len(disclosures),
        "upcoming_calendar_events": upcoming_cal[:10],
        "bulk_block_deals": pt_deals[:10],
        "source_coverage_matrix": coverage_matrix,
        "dual_exchange_clearance_complete": len(missing_corp_feeds) == 0,
        "honesty_disclosure": (
            "All mandatory exchange feeds verified." if len(missing_corp_feeds) == 0
            else f"4/5 NSE feeds verified where available; {', '.join(missing_corp_feeds)} strictly NOT_CONFIGURED — never mark unverified disclosures as safe."
        ),
    }


def evaluate_twelve_methods(
    *,
    member: dict[str, Any],
    features: dict[str, Any],
    benchmark_mapping: dict[str, Any],
    market_report: dict[str, Any],
    score_breakdown: dict[str, Any],
    rules: list[dict[str, Any]],
    pattern_result: dict[str, Any],
    mtf_result: dict[str, Any],
    sr_context_v2: dict[str, Any],
    news_intel: dict[str, Any],
    derivatives: dict[str, Any] | None,
    participant_context: list[dict[str, Any]] | None,
    trade_plan_preview: dict[str, Any] | None,
) -> dict[str, Any]:
    """Produce structured 12-Method Diagnostic Matrix across all 4 categories (15 fields per method)."""
    cats = (score_breakdown or {}).get("categories") or {}
    rule_by_id = {r["rule_id"]: r for r in rules}
    sym = member["symbol"]
    bk = features.get("breakout") or {}
    rets = features.get("returns") or {}
    mom = features.get("supporting_momentum") or {}
    ma = features.get("moving_averages") or {}
    ps = features.get("price_structure") or {}
    vol = features.get("volume") or {}
    deliv = features.get("delivery") or {}
    rs = features.get("relative_strength") or {}
    bench_id = benchmark_mapping.get("primary_benchmark_id")
    bench_info = (market_report.get("benchmark_performance") or {}).get(bench_id) or {}
    hist_n = int(features.get("history_sessions") or 0)
    as_of = features.get("as_of_date")

    def _r_lists(rids: list[str]) -> tuple[list[str], list[str]]:
        p_out: list[str] = []
        f_out: list[str] = []
        for rid in rids:
            rr = rule_by_id.get(rid)
            if not rr:
                continue
            tag = f"{rid}: {rr['message']}"
            if rr.get("passed"):
                p_out.append(tag)
            else:
                f_out.append(tag)
        return p_out, f_out

    def _entry(
        method_id: str,
        method_name: str,
        category: str,
        policy_status: str,
        engine_role: str,
        evaluation_status: str,
        signal_direction: str,
        key_metrics: dict[str, Any],
        thresholds_checked: dict[str, Any],
        score_contribution: float,
        passed_conditions: list[str],
        failed_conditions: list[str],
        plain_english_summary: str,
        five_session_relevance: str,
        data_lineage: str,
    ) -> dict[str, Any]:
        return {
            "method_id": method_id,
            "method_name": method_name,
            "category": category,
            "policy_status": policy_status,
            "engine_role": engine_role,
            "evaluation_status": evaluation_status,
            "signal_direction": signal_direction,
            "key_metrics": key_metrics,
            "thresholds_checked": thresholds_checked,
            "score_contribution": round(float(score_contribution), 2),
            "passed_conditions": passed_conditions,
            "failed_conditions": failed_conditions,
            "plain_english_summary": plain_english_summary,
            "five_session_relevance": five_session_relevance,
            "data_lineage": data_lineage,
        }

    # Helper for reading exact subfeature earned points from screening_and_scoring.py
    def _sub_pts(cat_key: str, *sub_keys: str) -> float:
        sub = (cats.get(cat_key) or {}).get("subfeatures") or {}
        return sum(float((sub.get(sk) or {}).get("earned") or 0.0) for sk in sub_keys)

    # --- Category 1: Price Action ---
    p_m01, f_m01 = _r_lists(["SETUP-006", "SETUP-010", "SETUP-011"])
    m01_sig = "BULLISH" if bk.get("is_confirmed_breakout") and not f_m01 else ("WATCH" if bk.get("is_pre_breakout") else ("INVALIDATED" if bk.get("failed_breakout_detected") else "NEUTRAL_OR_FAIL"))
    m01 = _entry(
        "M01", "Breakout Trading", "Price Action", "ACTIVE", "ACTIVE_PRIMARY",
        "EVALUATED" if hist_n >= 20 else "INSUFFICIENT_HISTORY", m01_sig,
        {
            "primary_pattern": pattern_result.get("primary_pattern"),
            "active_breakout_ref": bk.get("active_breakout_ref"),
            "distance_to_breakout_pct": bk.get("distance_to_breakout_pct"),
            "close_in_range_pct": bk.get("close_in_range_pct"),
            "orb_triggered": (mtf_result.get("intraday_15m") or {}).get("orb_triggered"),
        },
        {"confirmed_close_above_prior_high": True, "no_chase_max_pct": 2.0, "no_failed_breakout": True},
        _sub_pts("trend_breakout_setup", "breakout_quality", "close_acceptance"),
        p_m01, f_m01,
        f"Primary pattern: {pattern_result.get('primary_pattern')}. " + (p_m01[0] if (bk.get("is_confirmed_breakout") and p_m01) else (f_m01[0] if f_m01 else "Awaiting daily breakout confirmation.")),
        "Core trigger for 1–5 session upside continuation when breakout clears overhead resistance with >=1.5R.",
        f"daily_bars:{sym} ({hist_n}d) + 15m_intraday ({mtf_result.get('intraday_15m', {}).get('bars_in_session', 0)} bars)",
    )

    m02 = _entry(
        "M02", "Pullback Trading", "Price Action", "DISABLED_BY_POLICY", "DISABLED_ZERO_WEIGHT",
        "DISABLED_BY_POLICY", "DISABLED",
        {"atr_pullback_trigger": None, "ema_retest_entry": False},
        {"policy_lock": "FORBIDDEN_BY_STRATEGY_CHARTER"},
        0.0,
        [],
        ["Policy Lock: Pullback/retest entries are explicitly disabled for this 1–5 session momentum-breakout engine."],
        "Disabled by strategy lock — engine buys confirmed breakouts above resistance, never pullback dips.",
        "Not used in 5-session selection; prevents catching falling knives during short hold windows.",
        "config:strategy_policy_lock",
    )

    p_m03, f_m03 = _r_lists(["SETUP-001"])
    r5p = round(rets["5d"] * 100.0, 2) if rets.get("5d") is not None else None
    m03_sig = "BULLISH" if (rets.get("5d") or -1) > 0 and (mom.get("rsi_14") or 0) >= 50 else ("BEARISH" if (rets.get("5d") or 0) < 0 else "NEUTRAL")
    m03 = _entry(
        "M03", "Momentum Trading", "Price Action", "ACTIVE", "ACTIVE_SUPPORTING",
        "EVALUATED" if hist_n >= 20 else "INSUFFICIENT_HISTORY", m03_sig,
        {
            "ret_1d_pct": round(rets["1d"] * 100.0, 2) if rets.get("1d") is not None else None,
            "ret_3d_pct": round(rets["3d"] * 100.0, 2) if rets.get("3d") is not None else None,
            "ret_5d_pct": r5p,
            "ret_10d_pct": round(rets["10d"] * 100.0, 2) if rets.get("10d") is not None else None,
            "ret_20d_pct": round(rets["20d"] * 100.0, 2) if rets.get("20d") is not None else None,
            "ret_50d_pct": round(rets["50d"] * 100.0, 2) if rets.get("50d") is not None else None,
            "roc_5_pct": mom.get("roc_5_pct"),
            "roc_20_pct": mom.get("roc_20_pct"),
            "rsi_14": mom.get("rsi_14"),
            "macd_histogram": mom.get("macd_histogram"),
            "macd_momentum_direction": mom.get("macd_momentum_direction"),
        },
        {"min_5d_return_pct": 0.0, "rsi_divergence_warning": (mom.get("rsi_divergence") or {}).get("type")},
        _sub_pts("individual_relative_strength", "3d_10d_consistency"),
        p_m03, f_m03,
        f"5D compounded return {r5p if r5p is not None else '—'}%, RSI(14) {mom.get('rsi_14') or '—'}, MACD histogram {mom.get('macd_momentum_direction')}.",
        "Short-horizon momentum acceleration helps breakouts follow through quickly within 5 sessions.",
        f"daily_bars:{sym} (as_of={as_of})",
    )

    # --- Category 2: Volume & Flows ---
    p_m04, f_m04 = _r_lists(["SETUP-007", "ELIG-004"])
    v_ratio = vol.get("volume_ratio_20d")
    is_dist_red = bool((rets.get("1d") or 0.0) < 0 and (v_ratio or 0.0) >= 1.5)
    m04 = _entry(
        "M04", "Volume Expansion", "Volume & Flows", "ACTIVE", "ACTIVE_PRIMARY",
        "EVALUATED" if v_ratio is not None else "INSUFFICIENT_HISTORY",
        "BULLISH" if (v_ratio or 0.0) >= 1.5 and not is_dist_red else ("CAUTION_DISTRIBUTION" if is_dist_red else "NEUTRAL_OR_LOW"),
        {
            "today_volume": vol.get("today_volume"),
            "prior_20d_avg_volume_excl_today": vol.get("prior_20d_avg_volume"),
            "volume_ratio_20d": v_ratio,
            "obv_trend": vol.get("obv_trend"),
            "distribution_flag": is_dist_red,
            "median_20d_traded_value_cr": round(float(vol.get("median_traded_value_20d_inr") or 0.0) / 1e7, 2),
        },
        {"min_volume_ratio_20d": 1.5, "min_20d_median_turnover_cr": 5.0},
        _sub_pts("volume_delivery", "breakout_relative_volume", "obv_trend"),
        p_m04, f_m04,
        f"Session volume ratio {f'{v_ratio:.2f}x' if v_ratio is not None else 'N/A'} vs prior 20D average (excl. today); OBV {vol.get('obv_trend')}.",
        "Breakouts without >=1.5x volume expansion carry high false-breakout risk over 1–5 sessions.",
        f"daily_bars:{sym}",
    )

    deliv_avail = bool(deliv.get("available"))
    p_m05, f_m05 = _r_lists(["SETUP-008", "DATA-003"])
    d_rat = deliv.get("delivery_ratio_20d")
    m05 = _entry(
        "M05", "Delivery Buying", "Volume & Flows", "ACTIVE", "ACTIVE_PRIMARY",
        "EVALUATED" if deliv_avail else "NOT_EVALUABLE",
        "BULLISH" if (deliv_avail and (d_rat or 0.0) >= 1.0) else ("NEUTRAL_OR_LOW" if deliv_avail else "NOT_EVALUABLE"),
        {
            "delivery_pct": deliv.get("today_delivery_pct"),
            "deliverable_qty": deliv.get("deliverable_qty"),
            "own_20d_delivery_median_pct": deliv.get("prior_20d_median_pct"),
            "delivery_ratio_20d": d_rat,
            "delivery_status": "AVAILABLE" if deliv_avail else "NOT_EVALUABLE",
        },
        {"min_ratio_vs_own_20d_median": 1.0, "missing_data_policy": "NOT_EVALUABLE_ZERO_POINTS"},
        _sub_pts("volume_delivery", "delivery_vs_own_20d_median") if deliv_avail else 0.0,
        p_m05, f_m05,
        (f"Delivery {deliv.get('today_delivery_pct')}% ({d_rat}x vs own 20D median {deliv.get('prior_20d_median_pct')}%)." if deliv_avail
         else "Official NSE delivery data NOT_EVALUABLE (never treated as 0; zero points awarded)."),
        "Cash-equity delivery expansion supports multi-day follow-through vs pure intraday churn.",
        f"nse_swing_daily_delivery:{sym}",
    )

    p_m06, f_m06 = _r_lists(["SETUP-002"])
    rs_n = rs.get("rs_vs_nifty_5d")
    rs_b = rs.get("rs_vs_benchmark_5d")
    m06 = _entry(
        "M06", "Relative Strength", "Volume & Flows", "ACTIVE", "ACTIVE_PRIMARY",
        "EVALUATED" if rs_n is not None else "INSUFFICIENT_HISTORY",
        "BULLISH" if (rs_n or -1) > 0 and (rs_b or 0) >= 0 else ("MIXED" if (rs_n or -1) > 0 else "BEARISH"),
        {
            "rs_vs_nifty_5d_pp": round(rs_n * 100.0, 2) if rs_n is not None else None,
            "rs_vs_nifty_10d_pp": round(rs["rs_vs_nifty_10d"] * 100.0, 2) if rs.get("rs_vs_nifty_10d") is not None else None,
            "rs_vs_primary_benchmark_5d_pp": round(rs_b * 100.0, 2) if rs_b is not None else None,
            "primary_benchmark_id": bench_id,
        },
        {"min_rs_vs_nifty_5d_pp": 0.0},
        _sub_pts("individual_relative_strength", "5d_excess_vs_nifty", "5d_excess_vs_benchmark"),
        p_m06, f_m06,
        f"5D excess vs Nifty 50: {f'{rs_n*100:+.2f}pp' if rs_n is not None else '—'}; vs {bench_id}: {f'{rs_b*100:+.2f}pp' if rs_b is not None else '—'}.",
        "Leadership relative to Nifty & sector drives 1–5 session institutional preference.",
        f"daily_bars:{sym} vs NIFTY_50 & {bench_id}",
    )

    # --- Category 3: Technical Analysis ---
    p_m07, f_m07 = _r_lists(["SETUP-004", "SETUP-005", "SETUP-009"])
    m07_bull = bool(ma.get("close_above_ema20") and ma.get("ema20_rising") and ps.get("hh_hl_positive"))
    m07 = _entry(
        "M07", "Trend & Moving Averages", "Technical Analysis", "ACTIVE", "ACTIVE_PRIMARY",
        "EVALUATED" if hist_n >= 20 else "INSUFFICIENT_HISTORY",
        "BULLISH" if m07_bull else ("MIXED" if ma.get("close_above_ema20") else "BEARISH"),
        {
            "ema_9": ma.get("ema_9"),
            "ema_20": ma.get("ema_20"),
            "ema_50": ma.get("ema_50"),
            "sma_200": ma.get("sma_200"),
            "ema20_rising": ma.get("ema20_rising"),
            "hh_hl_positive": ps.get("hh_hl_positive"),
            "weekly_status": (mtf_result.get("weekly") or {}).get("status"),
        },
        {"close_above_ema20": True, "ema20_rising_5d": True, "hh_hl_5d": True, "sma200_ready_ge_200": hist_n >= 200},
        _sub_pts("trend_breakout_setup", "ema20_trend", "ema50_trend", "hh_hl_structure"),
        p_m07, f_m07,
        f"Close {'above' if ma.get('close_above_ema20') else 'below'} 20 EMA ({ma.get('ema_20')}), 20 EMA {'rising' if ma.get('ema20_rising') else 'flat/falling'}, HH/HL={ps.get('hh_hl_positive')}.",
        "Ensures 5-session breakout trades align with upward short/medium moving-average slope.",
        f"daily_bars:{sym} (9/20/50 EMA, 200 SMA)",
    )

    m08 = _entry(
        "M08", "Support & Resistance", "Technical Analysis", "CONTEXT_ONLY", "CONTEXT_ONLY_ZERO_STANDALONE_SIGNAL",
        "CONTEXT_ONLY", "CONTEXT_ONLY",
        {
            "levels_count": len(sr_context_v2.get("levels") or []),
            "volume_profile_basis": sr_context_v2.get("volume_profile_basis"),
            "next_overhead_ref": next((l.get("price") for l in (sr_context_v2.get("levels") or []) if l.get("role") == "OVERHEAD_REF"), None),
            "realistic_r_post_cost": (trade_plan_preview or {}).get("realistic_r"),
        },
        {"standalone_entry_permitted": False, "min_overhead_net_r": 1.5},
        0.0,
        [],
        [],
        f"CONTEXT_ONLY ({sr_context_v2.get('volume_profile_basis')}): maps reference support/resistance zones & verifies >=1.5R headroom without acting as a standalone signal.",
        "Prevents entering a 5-session swing directly beneath nearby overhead resistance.",
        f"daily_bars:{sym} ({sr_context_v2.get('volume_profile_basis')})",
    )

    m09 = _entry(
        "M09", "Volatility & ATR", "Technical Analysis", "DISABLED_BY_POLICY", "DISABLED_ZERO_WEIGHT",
        "DISABLED_BY_POLICY", "DISABLED",
        {"atr_value": None, "atr_stop_used": False, "structural_stop_distance_pct": (trade_plan_preview or {}).get("stop_distance_pct")},
        {"policy_lock": "ZERO_ATR_CALCULATIONS_PERMITTED", "structural_stop_bounds_pct": "0.35% - 2.50%"},
        0.0,
        [],
        ["Policy Lock: Zero ATR calculations or ATR-based stops anywhere. Structural stops use breakout invalidation / 15m ORL within 0.35%–2.50%."],
        "Disabled by policy (NO ATR). Risk is bounded strictly via structural price invalidation (0.35%–2.50%).",
        "Prevents artificially wide volatility stops on 1–5 session cash swings.",
        "config:strategy_policy_lock",
    )

    # --- Category 4: Market Intelligence ---
    p_m10, f_m10 = _r_lists(["ELIG-009", "ELIG-010"])
    dual_ok = news_intel.get("dual_exchange_clearance_complete")
    m10_pts = _sub_pts("catalyst_positioning", "verified_positive_catalyst", "event_calendar_safety")
    m10 = _entry(
        "M10", "News & Catalysts", "Market Intelligence", "ACTIVE", "ACTIVE_GATE_AND_SCORING",
        "EVALUATED" if dual_ok else "PARTIAL_MISSING_BSE_FEED",
        "BLOCKED" if rule_by_id.get("ELIG-010") and not rule_by_id["ELIG-010"].get("passed") else ("NEUTRAL_UNVERIFIED" if not dual_ok else "CLEAR"),
        {
            "disclosures_in_window": news_intel.get("total_disclosures_in_window"),
            "upcoming_calendar_events": len(news_intel.get("upcoming_calendar_events") or []),
            "dual_exchange_clearance_complete": dual_ok,
            "missing_feeds": [c["source_code"] for c in (news_intel.get("source_coverage_matrix") or []) if c["status"] != "COMPLETE"],
        },
        {"require_5_of_5_corp_feeds": True, "no_imminent_earnings_blackout": True},
        m10_pts,
        p_m10, f_m10,
        str(news_intel.get("honesty_disclosure")),
        "Protects 1–5 session positions against sudden results/board-meeting gap risk.",
        f"phase4_research:{sym}",
    )

    d_info = derivatives or {}
    fno_app = bool(d_info.get("fno_applicable"))
    m11_pts = max(0.0, float((cats.get("catalyst_positioning") or {}).get("earned") or 0.0) - m10_pts)
    m11 = _entry(
        "M11", "F&O & Institutional Activity", "Market Intelligence", "ACTIVE", "ACTIVE_SUPPORTING",
        "EVALUATED" if (fno_app or news_intel.get("bulk_block_deals") or participant_context) else "CASH_ONLY_CONTEXT",
        "BULLISH" if (fno_app and (d_info.get("oi_change") or 0) > 0 and (rets.get("1d") or 0) > 0) else "NEUTRAL",
        {
            "stock_specific_fno": {
                "fno_applicable": fno_app,
                "futures_close": d_info.get("futures_close"),
                "futures_oi": d_info.get("futures_oi"),
                "oi_change": d_info.get("oi_change"),
                "futures_basis_pct": d_info.get("futures_basis_pct"),
                "fno_ban_flag": bool(d_info.get("ban_flag")),
                "bulk_block_deals_count": len(news_intel.get("bulk_block_deals") or []),
            },
            "market_wide_fii_dii_context": participant_context or [],
            "attribution_disclaimer": "Market-wide FII/DII participant statistics are macro context ONLY — NEVER individual stock ownership.",
        },
        {"cash_stock_fno_na_handled_fairly": True, "fno_ban_cash_long_allowed": True},
        m11_pts,
        [], [],
        (
            f"F&O futures OI chg={d_info.get('oi_change')}, basis={d_info.get('futures_basis_pct')}%, ban={bool(d_info.get('ban_flag'))}; "
            f"{len(news_intel.get('bulk_block_deals') or [])} stock deals. Market-wide FII/DII kept strictly separate."
            if fno_app else
            f"Cash-only equity (F&O N/A without penalty); {len(news_intel.get('bulk_block_deals') or [])} stock deals. Market-wide FII/DII kept macro-only."
        ),
        "Confirms derivative/bulk-deal alignment without penalizing non-F&O cash stocks or misattributing market-wide FII data.",
        f"nse_fno_udiff + bulk_block_deals + participant_oi",
    )

    p_m12, f_m12 = _r_lists(["SETUP-003", "ELIG-008"])
    m12 = _entry(
        "M12", "Sector Rotation", "Market Intelligence", "ACTIVE", "ACTIVE_PRIMARY",
        "EVALUATED",
        "BULLISH" if (bench_info.get("rs_vs_nifty_5d") or -1) > 0 else "BEARISH_OR_LAGGING",
        {
            "primary_benchmark_id": bench_id,
            "benchmark_type": benchmark_mapping.get("benchmark_type"),
            "benchmark_5d_return_pct": round(bench_info["return_5d"] * 100.0, 2) if bench_info.get("return_5d") is not None else None,
            "benchmark_rs_vs_nifty_5d_pp": round(bench_info["rs_vs_nifty_5d"] * 100.0, 2) if bench_info.get("rs_vs_nifty_5d") is not None else None,
            "peers_above_ema20_pct": round(float(bench_info.get("peers_above_ema20_pct") or 0.0) * 100.0, 1),
            "market_regime": market_report.get("regime"),
        },
        {"sector_rs_vs_nifty_positive": True, "parent_proxy_capped_at_8_of_15": True},
        float((cats.get("sector_peer_strength") or {}).get("earned") or 0.0),
        p_m12, f_m12,
        f"Benchmark {bench_id} ({benchmark_mapping.get('benchmark_type')}) 5D RS vs Nifty {round(float(bench_info.get('rs_vs_nifty_5d') or 0.0)*100.0, 2):+.2f}pp; market regime {market_report.get('regime')}.",
        "Trading breakouts inside leading sectors raises odds of 1–5 session follow-through.",
        f"index_bars:{bench_id} & universe_breadth",
    )

    methods = [m01, m02, m03, m04, m05, m06, m07, m08, m09, m10, m11, m12]
    bull_cnt = sum(1 for m in methods if m["policy_status"] == "ACTIVE" and m["signal_direction"] == "BULLISH")
    neu_cnt = sum(1 for m in methods if m["policy_status"] == "ACTIVE" and m["signal_direction"] in {"NEUTRAL", "WATCH", "MIXED", "NEUTRAL_UNVERIFIED"})
    bear_cnt = sum(1 for m in methods if m["policy_status"] == "ACTIVE" and m["signal_direction"] in {"BEARISH", "BEARISH_OR_LAGGING", "NEUTRAL_OR_FAIL", "NEUTRAL_OR_LOW", "CAUTION_DISTRIBUTION", "INVALIDATED", "BLOCKED"})
    ne_cnt = sum(1 for m in methods if m["evaluation_status"] in {"NOT_EVALUABLE", "INSUFFICIENT_HISTORY"})

    return {
        "total_methods": len(methods),
        "active_methods": sum(1 for m in methods if m["policy_status"] == "ACTIVE"),
        "context_only_methods": sum(1 for m in methods if m["policy_status"] == "CONTEXT_ONLY"),
        "disabled_by_policy_methods": sum(1 for m in methods if m["policy_status"] == "DISABLED_BY_POLICY"),
        "summary_counts": {
            "bullish_active": bull_cnt,
            "neutral_or_mixed": neu_cnt,
            "bearish_or_failed": bear_cnt,
            "not_evaluable": ne_cnt,
        },
        "methods": methods,
    }


def build_complete_stock_intelligence(
    *,
    member: dict[str, Any],
    bars: list[dict[str, Any]],
    delivery_records: list[dict[str, Any]] | None,
    intraday_bars: list[dict[str, Any]] | None,
    nifty_bars: list[dict[str, Any]] | None,
    features: dict[str, Any],
    benchmark_mapping: dict[str, Any],
    market_report: dict[str, Any],
    score_breakdown: dict[str, Any],
    rules: list[dict[str, Any]],
    state: str,
    decision_summary: str,
    trade_date: date,
    source_items: list[dict[str, Any]] | None = None,
    event_clusters: list[dict[str, Any]] | None = None,
    calendar_events: list[dict[str, Any]] | None = None,
    legacy_events: list[dict[str, Any]] | None = None,
    deals: list[dict[str, Any]] | None = None,
    derivatives: dict[str, Any] | None = None,
    participant_context: list[dict[str, Any]] | None = None,
    trade_plan_preview: dict[str, Any] | None = None,
    verified_corp_feeds: list[str] | None = None,
    missing_corp_feeds: list[str] | None = None,
    feed_run_ids: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Assemble full v2.0.0 Stock Intelligence packet for a single constituent."""
    memberships = member.get("memberships") or []
    bench_id = benchmark_mapping.get("primary_benchmark_id")
    bench_info = (market_report.get("benchmark_performance") or {}).get(bench_id) or {}
    bk = features.get("breakout") or {}
    vol = features.get("volume") or {}
    deliv = features.get("delivery") or {}
    rs = features.get("relative_strength") or {}

    five_sess = build_five_session_activity(
        bars=bars,
        delivery_records=delivery_records,
        nifty_bars=nifty_bars,
        benchmark_5d_return=bench_info.get("return_5d"),
        trade_date=trade_date,
    )
    two_week_sess = build_two_week_activity(
        bars=bars,
        delivery_records=delivery_records,
        nifty_bars=nifty_bars,
        benchmark_5d_return=bench_info.get("return_5d"),
        trade_date=trade_date,
        events_in_window=legacy_events,
    )
    sr_v2 = build_support_resistance_context(
        bars=bars,
        intraday_bars=intraday_bars,
        active_breakout_ref=bk.get("active_breakout_ref"),
        active_breakout_type=bk.get("best_breakout_type"),
        trade_date=trade_date,
    )
    patterns = detect_breakout_patterns(
        bars=bars,
        intraday_bars=intraday_bars,
        features=features,
        trade_date=trade_date,
    )
    mtf = build_multi_timeframe_analysis(
        bars=bars,
        intraday_bars=intraday_bars,
        features=features,
        pattern_result=patterns,
        trade_date=trade_date,
    )
    news_intel = build_news_and_corporate_intelligence(
        trade_date=trade_date,
        source_items=source_items,
        event_clusters=event_clusters,
        calendar_events=calendar_events,
        legacy_events=legacy_events,
        deals=deals,
        verified_corp_feeds=verified_corp_feeds or [],
        missing_corp_feeds=missing_corp_feeds or [],
        feed_run_ids=feed_run_ids or {},
    )
    twelve = evaluate_twelve_methods(
        member=member,
        features=features,
        benchmark_mapping=benchmark_mapping,
        market_report=market_report,
        score_breakdown=score_breakdown,
        rules=rules,
        pattern_result=patterns,
        mtf_result=mtf,
        sr_context_v2=sr_v2,
        news_intel=news_intel,
        derivatives=derivatives,
        participant_context=participant_context,
        trade_plan_preview=trade_plan_preview,
    )

    overhead_lvl = next((l for l in (sr_v2.get("levels") or []) if l.get("role") == "OVERHEAD_REF"), None)
    failed_rules = [r for r in rules if not r.get("passed") and r.get("severity") != "WARNING"]
    suitability = {
        "target_horizon": "MAX_5_NSE_TRADING_SESSIONS",
        "current_state": state,
        "why_consider_or_reject": decision_summary,
        "setup_quality": f"{patterns.get('primary_pattern')} (evidence {patterns.get('evidence_completeness_score')}/100)",
        "trend_alignment": f"{mtf.get('timeframe_agreement')} ({mtf.get('setup_maturity')})",
        "volume_and_delivery_backing": (
            f"Vol {vol.get('volume_ratio_20d') or 'N/A'}x · Delivery "
            + (f"{deliv.get('today_delivery_pct')}% ({deliv.get('delivery_ratio_20d')}x med)" if deliv.get("available") else "NOT_EVALUABLE")
        ),
        "relative_strength_leadership": (
            f"5D vs Nifty {round(rs['rs_vs_nifty_5d']*100, 2) if rs.get('rs_vs_nifty_5d') is not None else 'N/A'}pp"
        ),
        "overhead_room": (
            f"Next overhead ₹{overhead_lvl['price']} ({overhead_lvl['distance_pct']:+.2f}%)"
            if overhead_lvl and overhead_lvl.get("price") is not None else "No nearby overhead reference detected in lookback"
        ),
        "news_and_catalyst_safety": news_intel.get("honesty_disclosure"),
        "entry_stop_target_readiness": (
            f"CLEARED ({trade_plan_preview.get('realistic_r')}R)" if state in {"ENTRY_READY", "TRADE_CANDIDATE"} and trade_plan_preview
            else ("PROVISIONAL_AWAITING_CORP_CLEARANCE" if state == "PROVISIONAL_CANDIDATE" else f"NOT_READY ({len(failed_rules)} failed rules)")
        ),
        "next_action": mtf.get("inspect_next_timeframe"),
    }

    return {
        "intelligence_version": STOCK_INTELLIGENCE_VERSION,
        "identity_and_coverage": {
            "symbol": member["symbol"],
            "company_name": member.get("company_name"),
            "isin": member.get("isin"),
            "series": member.get("series") or "UNKNOWN",
            "security_type": member.get("security_type") or "MAINBOARD_EQUITY",
            "market_cap_bucket": classify_market_cap_bucket(memberships),
            "index_memberships": memberships,
            "industry": member.get("industry"),
            "sessions_available": int(features.get("history_sessions") or 0),
            "as_of_date": trade_date.isoformat(),
        },
        "five_session_activity": five_sess,
        "two_week_activity": two_week_sess,
        "support_resistance_context_v2": sr_v2,
        "news_and_corporate_intelligence": news_intel,
        "pattern_recognition": patterns,
        "multi_timeframe_analysis": mtf,
        "twelve_method_matrix": twelve,
        "five_session_suitability_summary": suitability,
    }
