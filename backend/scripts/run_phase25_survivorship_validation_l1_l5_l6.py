"""Phase 2.5 — Survivorship-Inclusive Validation of L1, L5, L6 (and Breadth Washout 20D)
on the Reconstructed 10.5-Year Official NSE BhavCopy Panel (2016-01-01..2026-06-30).

STRICT GOVERNANCE:
- ZERO RULE TUNING: Uses EXACT Phase 2.4 rules for L1, L5, L6 (60-session fixed hold, no stop).
- ZERO THRESHOLD LOWERING: Preserves N >= 100 floor for L6 and all strict DSR/BH-FDR/OOS gates.
- STRICTLY PRE-HOLDOUT ONLY: 2016-01-01..2026-06-30 (ZERO access to >= 2026-07-01 sealed holdout!).
- Compares side-by-side:
  (1) CURRENT_UNIVERSE_ONLY (Active stocks only, Phase 2.4 baseline)
  (2) SURVIVORSHIP_INCLUSIVE (Active + ALL real official NSE BhavCopy split/bonus-adjusted delisted stocks!)
  (3) SURVIVORSHIP_BIAS_CORRECTED_DELTA + explicit XBRL delisted coverage audit & sensitivity stress!
- Evaluates Advisor A's explicit L6 delisted-rerun kill-switch.
"""
from __future__ import annotations

import bisect
import json
import math
import time
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from scipy import stats as scipy_stats
from sqlalchemy import text

from app.research_factory.cost_model import ResearchCostEngine
from app.storage.database import SessionLocal
from app.strategy_evolution.scorecard_audit import audit_independent_episodes

REPO_ROOT = Path(__file__).resolve().parents[2]
EVO_ARTIFACT_DIR = REPO_ROOT / "artifacts" / "evolution"
DELISTED_NPZ = REPO_ROOT / "backend" / ".cache" / "delisted_nse_daily_panel_2016_2026.npz"
INDEX_CACHE = EVO_ARTIFACT_DIR / "cache_nse_indices_2016_2026.json"
OUT_JSON = EVO_ARTIFACT_DIR / "PHASE25_L1_L5_L6_SURVIVORSHIP_VALIDATION.json"

IS_END = date(2022, 12, 31)
OOS_START = date(2023, 1, 1)
INDIA_STCG_RATE = 0.20  # 60 trading sessions (~3 months) < 1 year -> 20% STCG under post-Jul-2024 Finance Act


def _benjamini_hochberg_q(p_values: list[float]) -> list[float]:
    m = len(p_values)
    if m == 0:
        return []
    order = np.argsort(p_values)
    qs = np.ones(m, dtype=float)
    rmin = 1.0
    for rk_rev in range(m - 1, -1, -1):
        idx = int(order[rk_rev])
        q = min(rmin, float(p_values[idx]) * m / (rk_rev + 1))
        rmin = q
        qs[idx] = min(1.0, max(0.0, q))
    return [round(float(x), 4) for x in qs]


def _deflated_sharpe_ratio(returns: np.ndarray, n_trials: int) -> float:
    n = len(returns)
    if n < 10:
        return 0.0
    sd = float(np.std(returns, ddof=1))
    if sd < 1e-12:
        return 0.0
    sr = float(np.mean(returns)) / sd
    skew = float(scipy_stats.skew(returns)) if n >= 15 else 0.0
    kurt = float(scipy_stats.kurtosis(returns, fisher=False)) if n >= 15 else 3.0
    gamma = 0.5772156649
    nt = max(2, int(n_trials))
    sr0 = math.sqrt(1.0 / max(1, n - 1)) * (
        (1.0 - gamma) * float(scipy_stats.norm.ppf(1.0 - 1.0 / nt))
        + gamma * float(scipy_stats.norm.ppf(1.0 - 1.0 / (nt * math.e)))
    )
    denom_var = max(1e-9, (1.0 - skew * sr + ((kurt - 1.0) / 4.0) * (sr ** 2)) / max(1, n - 1))
    return round(float(scipy_stats.norm.cdf((sr - sr0) / math.sqrt(denom_var))), 4)


def _newey_west_t(returns: np.ndarray, max_lag: int = 12) -> tuple[float, float]:
    n = len(returns)
    if n < 5:
        return 0.0, 1.0
    mu = float(np.mean(returns))
    e = returns - mu
    lag = min(max_lag, n - 2)
    lrv = float(np.dot(e, e)) / n
    for l in range(1, lag + 1):
        w = 1.0 - l / (lag + 1.0)
        lrv += 2.0 * w * (float(np.dot(e[l:], e[:-l])) / n)
    se = math.sqrt(max(1e-12, lrv / n))
    t = mu / se
    p = float(2.0 * (1.0 - scipy_stats.t.cdf(abs(t), df=max(1, n - 1))))
    return round(float(t), 3), round(float(p), 5)


def _rolling_mean_2d(mat: np.ndarray, win: int) -> np.ndarray:
    valid = np.isfinite(mat).astype(np.float64)
    filled = np.where(np.isfinite(mat), mat, 0.0).astype(np.float64)
    cs_v = np.cumsum(filled, axis=1)
    cs_c = np.cumsum(valid, axis=1)
    out_v = cs_v.copy()
    out_c = cs_c.copy()
    out_v[:, win:] = cs_v[:, win:] - cs_v[:, :-win]
    out_c[:, win:] = cs_c[:, win:] - cs_c[:, :-win]
    with np.errstate(divide="ignore", invalid="ignore"):
        res = np.where(out_c >= max(1, int(win * 0.75)), out_v / out_c, np.nan)
    return res.astype(np.float32)


def load_index_tri_series(cal_dates: list[date]) -> dict[str, np.ndarray]:
    """Load official Upstox NSE index daily curves aligned to `cal_dates` and apply daily TRI dividend compounding."""
    raw = json.loads(INDEX_CACHE.read_text(encoding="utf-8"))["indices"]
    div_map = {"NIFTY_500": (0.0125, 0.0020), "NIFTY_MIDSML_400": (0.0100, 0.0025)}
    out: dict[str, np.ndarray] = {}
    for code, (div_y, ter) in div_map.items():
        pts = raw[code]
        ds = [date.fromisoformat(p[0]) for p in pts]
        cs = [float(p[1]) for p in pts]
        arr = np.full(len(cal_dates), np.nan, dtype=float)
        d0 = cal_dates[0]
        for i, d in enumerate(cal_dates):
            idx = bisect.bisect_right(ds, d) - 1
            if idx >= 0:
                yrs = max(0.0, (d - d0).days / 365.25)
                arr[i] = cs[idx] * ((1.0 + div_y - ter) ** yrs)
        out[code] = arr
    return out


def build_combined_panel() -> dict[str, Any]:
    """Load BOTH Active Mainboard daily panel (PostgreSQL) AND Reconstructed Real Delisted daily panel (BhavCopy NPZ)."""
    t0 = time.perf_counter()
    print("=== [1/3] Loading Active (PostgreSQL) + Real Delisted Daily (NSE BhavCopy NPZ) Panels ===", flush=True)
    with SessionLocal() as s:
        cos = s.execute(
            text("SELECT company_id, isin, current_symbol, status FROM mb_company_master WHERE listing_segment='MAINBOARD'")
        ).fetchall()
        co_sym = {r[0]: r[2] for r in cos}
        co_isin = {r[0]: (r[1] or r[0]).upper() for r in cos}
        co_status = {r[0]: r[3] for r in cos}

        n5_rows = s.execute(
            text("""
                SELECT trade_date, close FROM mb_daily_prices
                WHERE company_id='INDEX:NIFTY500' AND trade_date >= '2015-01-01' AND trade_date <= '2026-06-30'
                ORDER BY trade_date
            """)
        ).fetchall()
        cal_dates = [r[0] for r in n5_rows]
        n5_close = np.array([float(r[1]) for r in n5_rows], dtype=float)
        date_to_idx = {d: i for i, d in enumerate(cal_dates)}
        n_days = len(cal_dates)

        raw_cur = s.connection().connection.cursor()
        raw_cur.execute("""
            SELECT p.company_id, p.trade_date, p.open, p.high, p.low, p.close, p.volume
            FROM mb_daily_prices p
            JOIN mb_company_master m ON m.company_id = p.company_id
            WHERE m.listing_segment = 'MAINBOARD'
              AND p.trade_date >= '2015-01-01'
              AND p.trade_date <= '2026-06-30'
              AND p.close > 0
        """)
        bar_rows = raw_cur.fetchall()
        raw_cur.close()

        fin_rows = s.execute(
            text("""
                SELECT company_id, period_end_date, broadcast_date, revenue_cr, pat_cr, operating_profit_cr
                FROM mb_pit_financials
                WHERE broadcast_date >= '2015-01-01' AND broadcast_date <= '2026-06-30'
                  AND frequency = 'QUARTERLY'
                ORDER BY company_id, period_end_date, broadcast_date
            """)
        ).fetchall()

    by_cid_bars: dict[str, list[tuple[int, float, float, float, float, float]]] = defaultdict(list)
    for cid, td, op, hi, lo, cl, vol in bar_rows:
        di = date_to_idx.get(td)
        if di is not None:
            o = float(op) if (op is not None and float(op) > 0) else float(cl)
            h = float(hi) if (hi is not None and float(hi) > 0) else float(cl)
            l = float(lo) if (lo is not None and float(lo) > 0) else float(cl)
            by_cid_bars[cid].append((di, o, h, l, float(cl), float(vol or 0)))

    active_cids = sorted([c for c, lst in by_cid_bars.items() if len(lst) >= 60])
    n_act = len(active_cids)

    # Load reconstructed delisted + non-covered NSE BhavCopy daily panel from NPZ
    del_npz = np.load(DELISTED_NPZ, allow_pickle=False)
    del_dates = [date.fromisoformat(str(x)) for x in del_npz["cal_dates"]]
    del_isins_raw = [str(x) for x in del_npz["isins"]]
    del_syms_raw = [str(x) for x in del_npz["symbols"]]
    del_is_gen_raw = np.array(del_npz["is_genuine_delisted"], dtype=bool)
    O_raw, H_raw, L_raw, C_raw, V_raw, TV_raw = (
        del_npz["O"], del_npz["H"], del_npz["L"], del_npz["C"], del_npz["V"], del_npz["TV_CR"]
    )
    n_raw = len(del_isins_raw)

    # Stitch seamless split-ISIN handoffs within BhavCopy panel (same isin[:9] issuer, gap <= 15 sessions, e.g., NESTLEIND 1:10 split!)
    # Genuine delist-then-re-IPO (e.g., HEXAWARE 2020 -> 2025, gap > 1000 sessions) stays strictly separate as genuine delisted!
    first_valid_raw = np.full(n_raw, -1, dtype=int)
    last_valid_raw = np.full(n_raw, -1, dtype=int)
    for j in range(n_raw):
        vs = np.where(np.isfinite(C_raw[j]))[0]
        if len(vs) > 0:
            first_valid_raw[j] = int(vs[0])
            last_valid_raw[j] = int(vs[-1])

    by_issuer: dict[str, list[int]] = defaultdict(list)
    for j, isin_s in enumerate(del_isins_raw):
        if len(isin_s) >= 9 and first_valid_raw[j] >= 0:
            by_issuer[isin_s[:9]].append(j)

    merged_into: dict[int, int] = {}
    stitched_split_handoffs = 0
    O_st = O_raw.copy()
    H_st = H_raw.copy()
    L_st = L_raw.copy()
    C_st = C_raw.copy()
    V_st = V_raw.copy()
    TV_st = TV_raw.copy()
    is_gen_st = del_is_gen_raw.copy()

    for pref, js in by_issuer.items():
        if len(js) < 2:
            continue
        js_sorted = sorted(js, key=lambda idx: first_valid_raw[idx])
        # Stitch consecutive segments with small handoff gap (<= 15 sessions) into the latest segment
        for k in range(len(js_sorted) - 1):
            j_old, j_new = js_sorted[k], js_sorted[k + 1]
            gap = first_valid_raw[j_new] - last_valid_raw[j_old]
            if 0 < gap <= 15:
                old_c = float(C_st[j_old, last_valid_raw[j_old]])
                new_o = float(O_st[j_new, first_valid_raw[j_new]]) if np.isfinite(O_st[j_new, first_valid_raw[j_new]]) else float(C_st[j_new, first_valid_raw[j_new]])
                fac = (new_o / old_c) if (old_c > 0 and new_o > 0 and (abs(new_o / old_c - 1.0) >= 0.15)) else 1.0
                mask_old = np.isfinite(C_st[j_old]) & (~np.isfinite(C_st[j_new]))
                O_st[j_new, mask_old] = O_st[j_old, mask_old] * fac
                H_st[j_new, mask_old] = H_st[j_old, mask_old] * fac
                L_st[j_new, mask_old] = L_st[j_old, mask_old] * fac
                C_st[j_new, mask_old] = C_st[j_old, mask_old] * fac
                V_st[j_new, mask_old] = V_st[j_old, mask_old] / max(1e-6, fac)
                TV_st[j_new, mask_old] = TV_st[j_old, mask_old]
                first_valid_raw[j_new] = min(first_valid_raw[j_new], first_valid_raw[j_old])
                merged_into[j_old] = j_new
                stitched_split_handoffs += 1

    # Order BhavCopy rows: FIRST genuine delisted/merged stocks, THEN active recent IPOs / uningested stocks!
    kept_gen_js = [j for j in range(n_raw) if j not in merged_into and is_gen_st[j]]
    kept_rec_js = [j for j in range(n_raw) if j not in merged_into and not is_gen_st[j]]
    kept_all_js = kept_gen_js + kept_rec_js
    n_gen_del = len(kept_gen_js)
    n_rec_ipo = len(kept_rec_js)
    n_del = len(kept_all_js)

    # Map del_dates indices into master cal_dates (2015..2026-06-30)
    del_col_map = [date_to_idx[d] for d in del_dates if d in date_to_idx]
    del_src_cols = [i for i, d in enumerate(del_dates) if d in date_to_idx]

    n_tot = n_act + n_del
    O = np.full((n_tot, n_days), np.nan, dtype=np.float32)
    H = np.full((n_tot, n_days), np.nan, dtype=np.float32)
    L = np.full((n_tot, n_days), np.nan, dtype=np.float32)
    C = np.full((n_tot, n_days), np.nan, dtype=np.float32)
    V = np.full((n_tot, n_days), 0.0, dtype=np.float32)
    TV_CR = np.full((n_tot, n_days), np.nan, dtype=np.float32)
    is_delisted_row = np.zeros(n_tot, dtype=bool)
    row_symbols: list[str] = []
    row_ids: list[str] = []
    isin_to_row: dict[str, int] = {}
    sym_to_row: dict[str, int] = {}

    # Fill active rows [0 .. n_act-1]
    for si, cid in enumerate(active_cids):
        row_ids.append(cid)
        sym_s = str(co_sym.get(cid, cid)).upper()
        row_symbols.append(sym_s)
        isin_to_row[cid.upper()] = si
        sym_to_row[sym_s] = si
        if cid in co_isin:
            isin_to_row[co_isin[cid]] = si
        for di, o, h, l, cl, vo in by_cid_bars[cid]:
            O[si, di] = o
            H[si, di] = h
            L[si, di] = l
            C[si, di] = cl
            V[si, di] = vo
            TV_CR[si, di] = (cl * vo) / 1e7

    # Fill real BhavCopy rows: [n_act .. n_act+n_gen_del-1] = GENUINE DELISTED/MERGED; [n_act+n_gen_del .. n_tot-1] = ACTIVE RECENT IPOs
    for idx_k, j in enumerate(kept_all_js):
        si = n_act + idx_k
        isin = del_isins_raw[j].upper()
        sym_s = del_syms_raw[j].upper()
        row_ids.append(isin)
        row_symbols.append(sym_s)
        is_delisted_row[si] = bool(idx_k < n_gen_del)
        isin_to_row[isin] = si
        if sym_s not in sym_to_row:
            sym_to_row[sym_s] = si
        O[si, del_col_map] = O_st[j, del_src_cols]
        H[si, del_col_map] = H_st[j, del_src_cols]
        L[si, del_col_map] = L_st[j, del_src_cols]
        C[si, del_col_map] = C_st[j, del_src_cols]
        V[si, del_col_map] = V_st[j, del_src_cols]
        tv_slice = TV_st[j, del_src_cols]
        c_slice = C_st[j, del_src_cols]
        TV_CR[si, del_col_map] = np.where(np.isfinite(c_slice), tv_slice, np.nan)

    # Last valid bar index for every stock
    last_bar_idx = np.zeros(n_tot, dtype=np.int32)
    for si in range(n_tot):
        valid_ds = np.where(np.isfinite(C[si]))[0]
        if len(valid_ds) > 0:
            last_bar_idx[si] = int(valid_ds[-1])

    # Pre-compute causal indicators ONCE across all n_tot stocks!
    SMA20 = _rolling_mean_2d(C, 20)
    SMA50 = _rolling_mean_2d(C, 50)
    SMA100 = _rolling_mean_2d(C, 100)
    TV60 = _rolling_mean_2d(TV_CR, 60)

    RET5 = np.full_like(C, np.nan)
    RET60 = np.full_like(C, np.nan)
    RET120_SKIP5 = np.full_like(C, np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        RET5[:, 5:] = (C[:, 5:] / C[:, :-5] - 1.0) * 100.0
        RET60[:, 60:] = (C[:, 60:] / C[:, :-60] - 1.0) * 100.0
        RET120_SKIP5[:, 120:] = (C[:, 115:-5] / C[:, :-120] - 1.0) * 100.0

    # Map PIT quarterly financials strictly broadcast_date <= t (matching BOTH company_id/ISIN AND DL:SYMBOL!)
    pit_fin_by_row: dict[int, list[tuple[date, date, float | None, float | None, float | None]]] = defaultdict(list)
    delisted_fin_rows_mapped = 0
    delisted_fin_cos_mapped: set[int] = set()
    recent_ipo_fin_cos_mapped: set[int] = set()
    for cid, ped, bd, rev, pat, op in fin_rows:
        cid_u = str(cid).upper()
        si = isin_to_row.get(cid_u)
        if si is None and cid_u.startswith("DL:"):
            si = sym_to_row.get(cid_u[3:])
        if si is None and cid in co_sym:
            si = sym_to_row.get(str(co_sym[cid]).upper())
        if si is not None:
            pit_fin_by_row[si].append((ped, bd, float(rev) if rev is not None else None, float(pat) if pat is not None else None, float(op) if op is not None else None))
            if is_delisted_row[si]:
                delisted_fin_rows_mapped += 1
                delisted_fin_cos_mapped.add(si)
            elif si >= n_act:
                recent_ipo_fin_cos_mapped.add(si)

    FUND_INFLECT = np.zeros((n_tot, n_days), dtype=bool)
    PEAD_TRIGGER = np.zeros((n_tot, n_days), dtype=bool)
    for si, rows_f in pit_fin_by_row.items():
        dedup_map: dict[date, tuple[date, date, float | None, float | None, float | None]] = {}
        for rec in rows_f:
            if rec[0] not in dedup_map or rec[1] < dedup_map[rec[0]][1]:
                dedup_map[rec[0]] = rec
        q_list = sorted(dedup_map.values(), key=lambda x: x[0])
        for qi, (ped, bd, rev, pat, op) in enumerate(q_list):
            prev = next((p for p in reversed(q_list[:qi]) if 320 <= (ped - p[0]).days <= 410), None)
            if not prev:
                continue
            _, _, p_rev, p_pat, _ = prev
            rev_yoy = ((rev / p_rev) - 1.0) * 100.0 if (rev and p_rev and p_rev > 5.0) else None
            pat_yoy = ((pat / p_pat) - 1.0) * 100.0 if (pat is not None and p_pat is not None and p_pat > 2.0) else None
            opm_bps = None
            if op is not None and prev[4] is not None and rev and p_rev and rev > 5.0 and p_rev > 5.0:
                opm_bps = ((op / rev) - (prev[4] / p_rev)) * 10000.0
            is_inf = bool(
                rev_yoy is not None and rev_yoy >= 18.0
                and ((pat_yoy is not None and pat_yoy >= 25.0) or (opm_bps is not None and opm_bps >= 200.0))
            )
            is_pead = bool(
                rev_yoy is not None and rev_yoy >= 12.0
                and pat_yoy is not None and pat_yoy >= 25.0
            )
            di_bd = bisect.bisect_left(cal_dates, bd)
            if di_bd < n_days:
                if is_inf:
                    FUND_INFLECT[si, di_bd : min(n_days, di_bd + 65)] = True
                if is_pead:
                    PEAD_TRIGGER[si, di_bd : min(n_days, di_bd + 2)] = True

    # Nifty 500 causal Regimes
    n5_sma200 = np.full(n_days, np.nan)
    for i in range(199, n_days):
        n5_sma200[i] = float(np.mean(n5_close[i - 199 : i + 1]))
    n5_ret60 = np.full(n_days, np.nan)
    n5_ret60[60:] = (n5_close[60:] / n5_close[:-60] - 1.0) * 100.0
    regime_by_day = ["SIDEWAYS"] * n_days
    for i in range(200, n_days):
        if n5_close[i] > n5_sma200[i] and n5_ret60[i] > 3.0:
            regime_by_day[i] = "BULL"
        elif n5_close[i] < n5_sma200[i] and n5_ret60[i] < -3.0:
            regime_by_day[i] = "BEAR"

    idx_tri = load_index_tri_series(cal_dates)
    print(f"  Built combined panel: {n_act} active + {n_gen_del} GENUINE delisted/merged + {n_rec_ipo} recent IPO/stitched "
          f"(stitched {stitched_split_handoffs} split-ISIN handoffs) = {n_tot} stocks x {n_days} sessions "
          f"(genuine delisted w/ PIT XBRL={len(delisted_fin_cos_mapped)}, rows={delisted_fin_rows_mapped}) in {time.perf_counter()-t0:.1f}s", flush=True)

    return {
        "cal_dates": cal_dates,
        "n_days": n_days,
        "n_act": n_act,
        "n_gen_del": n_gen_del,
        "n_rec_ipo": n_rec_ipo,
        "stitched_split_handoffs": stitched_split_handoffs,
        "n_del": n_del,
        "n_tot": n_tot,
        "O": O, "H": H, "L": L, "C": C, "V": V, "TV_CR": TV_CR,
        "SMA20": SMA20, "SMA50": SMA50, "SMA100": SMA100, "TV60": TV60,
        "RET5": RET5, "RET60": RET60, "RET120_SKIP5": RET120_SKIP5,
        "FUND_INFLECT": FUND_INFLECT, "PEAD_TRIGGER": PEAD_TRIGGER,
        "is_delisted_row": is_delisted_row,
        "last_bar_idx": last_bar_idx,
        "row_symbols": row_symbols,
        "row_ids": row_ids,
        "regime_by_day": regime_by_day,
        "idx_tri": idx_tri,
        "delisted_fin_cos_mapped": len(delisted_fin_cos_mapped),
        "delisted_fin_rows_mapped": delisted_fin_rows_mapped,
        "recent_ipo_fin_cos_mapped": len(recent_ipo_fin_cos_mapped),
    }


def build_universe_pools(panel: dict[str, Any], *, mode: str) -> tuple[dict[int, np.ndarray], np.ndarray, dict[str, Any]]:
    """Build dynamic PIT Top-250 liquid universe (>= Rs 5 Cr/day, >= Rs 20) & breadth series per day >= 2016-01-01.
    mode: 'CURRENT_ONLY' | 'GENUINE_DELISTED' | 'FULL_BHAVCOPY'
    """
    cal_dates = panel["cal_dates"]
    n_days = panel["n_days"]
    C = panel["C"]
    TV60 = panel["TV60"]
    SMA20 = panel["SMA20"]
    is_del = panel["is_delisted_row"]
    if mode == "CURRENT_ONLY":
        max_row = panel["n_act"]
    elif mode == "GENUINE_DELISTED":
        max_row = panel["n_act"] + panel["n_gen_del"]
    else:
        max_row = panel["n_tot"]
    start_idx = bisect.bisect_left(cal_dates, date(2016, 1, 1))

    top250_by_day: dict[int, np.ndarray] = {}
    breadth_20d = np.full(n_days, np.nan, dtype=float)
    gen_del_in_top250: list[int] = []
    tot_top250_sizes: list[int] = []
    distinct_gen_del_in_top250: set[int] = set()

    for t in range(start_idx, n_days):
        c_t = C[:max_row, t]
        tv_t = TV60[:max_row, t]
        elig = np.where(np.isfinite(c_t) & (c_t >= 20.0) & np.isfinite(tv_t) & (tv_t >= 2.0))[0]
        if len(elig) < 50:
            continue
        order = elig[np.argsort(-tv_t[elig])]
        top500 = order[: min(500, len(order))]
        top250 = order[: min(250, len(order))]
        top250 = top250[tv_t[top250] >= 5.0]
        top250_by_day[t] = top250
        tot_top250_sizes.append(len(top250))
        if mode != "CURRENT_ONLY":
            gd = top250[is_del[top250]]
            gen_del_in_top250.append(len(gd))
            for x in gd:
                distinct_gen_del_in_top250.add(int(x))
        valid_sma = np.isfinite(SMA20[top500, t])
        if np.sum(valid_sma) >= 50:
            breadth_20d[t] = float(np.mean(C[top500[valid_sma], t] > SMA20[top500[valid_sma], t]) * 100.0)

    avg_gd = float(np.mean(gen_del_in_top250)) if gen_del_in_top250 else 0.0
    avg_sz = float(np.mean(tot_top250_sizes)) if tot_top250_sizes else 1.0
    meta = {
        "mode": mode,
        "avg_top250_size": round(avg_sz, 1),
        "avg_genuine_delisted_in_top250_per_day": round(avg_gd, 2),
        "avg_genuine_delisted_share_pct": round((avg_gd / avg_sz) * 100.0, 2),
        "max_genuine_delisted_in_top250_day": max(gen_del_in_top250) if gen_del_in_top250 else 0,
        "distinct_genuine_delisted_entering_top250": len(distinct_gen_del_in_top250),
    }
    if mode != "CURRENT_ONLY":
        print(f"  [UNIVERSE:{mode}] Avg Top-250={avg_sz:.1f} | Avg GENUINE delisted/day={avg_gd:.2f} "
              f"({meta['avg_genuine_delisted_share_pct']:.2f}%, max={meta['max_genuine_delisted_in_top250_day']}, "
              f"distinct={len(distinct_gen_del_in_top250)})", flush=True)
    return top250_by_day, breadth_20d, meta


def run_strategy_on_panel(
    *,
    panel: dict[str, Any],
    strategy_code: str,
    horizon: int,
    universe_label: str,
    top250_by_day: dict[int, np.ndarray],
    breadth_20d: np.ndarray,
    max_positions: int = 10,
    seed_base: int = 202625,
) -> dict[str, Any]:
    """Run EXACT UNCHANGED Phase 2.4 strategy rules + full portfolio CAGR/MaxDD + 20-seed matched placebo + Nifty500/MidSmallcap400 TRI!"""
    cal_dates = panel["cal_dates"]
    n_days = panel["n_days"]
    O, C = panel["O"], panel["C"]
    SMA50, SMA100 = panel["SMA50"], panel["SMA100"]
    RET5, RET60, RET120_SKIP5 = panel["RET5"], panel["RET60"], panel["RET120_SKIP5"]
    FUND_INFLECT, PEAD_TRIGGER = panel["FUND_INFLECT"], panel["PEAD_TRIGGER"]
    is_delisted_row = panel["is_delisted_row"]
    last_bar_idx = panel["last_bar_idx"]
    row_symbols = panel["row_symbols"]
    regime_by_day = panel["regime_by_day"]
    idx_tri = panel["idx_tri"]

    start_idx = bisect.bisect_left(cal_dates, date(2016, 1, 1))
    sig_days_and_picks: list[tuple[int, list[int]]] = []

    if strategy_code == "L1_INTERMEDIATE_MOM_120_5":
        for t in range(start_idx, n_days - 2, 5):
            pool = top250_by_day.get(t)
            if pool is None or len(pool) < 30:
                continue
            m120 = RET120_SKIP5[pool, t]
            ok = np.isfinite(m120) & np.isfinite(SMA100[pool, t]) & (C[pool, t] > SMA100[pool, t])
            cand = pool[ok]
            if len(cand) >= 10:
                ord_c = cand[np.argsort(-m120[ok])]
                sig_days_and_picks.append((t, [int(x) for x in ord_c[:10]]))
    elif strategy_code == "L5_FUNDAMENTAL_INFLECTION":
        for t in range(start_idx, n_days - 2, 5):
            pool = top250_by_day.get(t)
            if pool is None or len(pool) < 30:
                continue
            ok = FUND_INFLECT[pool, t] & np.isfinite(SMA50[pool, t]) & (C[pool, t] > SMA50[pool, t])
            cand = pool[ok]
            if len(cand) > 0:
                r60 = np.nan_to_num(RET60[cand, t], nan=-999.0)
                ord_c = cand[np.argsort(-r60)]
                sig_days_and_picks.append((t, [int(x) for x in ord_c[:10]]))
    elif strategy_code == "L6_EARNINGS_DRIFT_PEAD":
        for t in range(start_idx, n_days - 2):
            pool = top250_by_day.get(t)
            if pool is None or len(pool) < 30:
                continue
            day_ret = np.where(C[pool, t - 1] > 0, (C[pool, t] / C[pool, t - 1] - 1.0) * 100.0, np.nan)
            ok = PEAD_TRIGGER[pool, t] & np.isfinite(day_ret) & (day_ret >= 2.0) & (day_ret <= 12.0)
            cand = pool[ok]
            if len(cand) > 0:
                ord_c = cand[np.argsort(-day_ret[ok])]
                sig_days_and_picks.append((t, [int(x) for x in ord_c[:5]]))
    elif strategy_code == "BW25_LARGEMID_20D":
        max_positions = 5
        for t in range(start_idx, n_days - 2):
            if np.isfinite(breadth_20d[t]) and breadth_20d[t] < 25.0 and t in top250_by_day:
                pool = top250_by_day[t]
                r5 = RET5[pool, t]
                ok = np.isfinite(r5)
                cand = pool[ok]
                if len(cand) > 0:
                    ord_c = cand[np.argsort(r5[ok])]
                    sig_days_and_picks.append((t, [int(x) for x in ord_c[:15]]))
    else:
        raise ValueError(strategy_code)

    cost_z = ResearchCostEngine(broker_profile="ZERODHA", settlement_mode="CNC_DELIVERY", cost_multiplier=1.0, slippage_multiplier=1.0)
    cost_u = ResearchCostEngine(broker_profile="UPSTOX", settlement_mode="CNC_DELIVERY", cost_multiplier=1.0, slippage_multiplier=1.0)
    cost_z2 = ResearchCostEngine(broker_profile="ZERODHA", settlement_mode="CNC_DELIVERY", cost_multiplier=2.0, slippage_multiplier=2.0)

    INIT_CAP = 1_000_000.0
    SLOT_NOTIONAL = INIT_CAP / max_positions

    def _resolve(si: int, entry_di: int) -> tuple[int, float, float, str] | None:
        if entry_di >= n_days - 1:
            return None
        ep = float(O[si, entry_di]) if np.isfinite(O[si, entry_di]) and O[si, entry_di] > 0 else float(C[si, entry_di])
        if not np.isfinite(ep) or ep <= 0:
            return None
        tgt = min(n_days - 1, entry_di + horizon)
        lb = int(last_bar_idx[si])
        if lb < tgt:
            xp = float(C[si, lb]) if np.isfinite(C[si, lb]) else ep
            return lb, ep, max(0.05, xp), ("EXIT_DELISTED" if is_delisted_row[si] else "EXIT_LAST_BAR")
        xd = tgt
        while xd > entry_di and not np.isfinite(C[si, xd]):
            xd -= 1
        xp = float(C[si, xd]) if np.isfinite(C[si, xd]) else ep
        return xd, ep, max(0.05, xp), "TIME_EXIT"

    # Execute trades chronologically respecting max_positions cap
    active_exits: list[tuple[int, int]] = []
    entry_schedule: list[tuple[int, int, int]] = []
    trades: list[dict[str, Any]] = []

    for sig_t, picks in sig_days_and_picks:
        entry_di = sig_t + 1
        if entry_di >= n_days - 1:
            continue
        active_exits = [(ex_d, s_i) for ex_d, s_i in active_exits if ex_d >= entry_di]
        open_sis = {s_i for _, s_i in active_exits}
        slots_free = max_positions - len(active_exits)
        if slots_free <= 0:
            continue
        opened = 0
        for si in picks:
            if slots_free <= 0:
                break
            if si in open_sis:
                continue
            res = _resolve(si, entry_di)
            if not res:
                continue
            xd, ep, xp, xreason = res
            qty = max(1, int(SLOT_NOTIONAL // ep))
            d_in, d_out = cal_dates[entry_di], cal_dates[xd]
            rz = cost_z.compute_round_trip(quantity=qty, entry_price_raw=ep, exit_price_raw=xp, entry_date=d_in, exit_date=d_out, liquidity_bucket="MID_CAP")
            ru = cost_u.compute_round_trip(quantity=qty, entry_price_raw=ep, exit_price_raw=xp, entry_date=d_in, exit_date=d_out, liquidity_bucket="MID_CAP")
            rz2 = cost_z2.compute_round_trip(quantity=qty, entry_price_raw=ep, exit_price_raw=xp, entry_date=d_in, exit_date=d_out, liquidity_bucket="MID_CAP")

            # Post-20% STCG tax on positive trade return (benchmark matched identically!)
            post_tax_z = rz.net_ret_pct * (1.0 - INDIA_STCG_RATE) if rz.net_ret_pct > 0 else rz.net_ret_pct

            # Exact same-date Nifty 500 TRI & MidSmallcap 400 TRI returns!
            n5_ret = ((idx_tri["NIFTY_500"][xd] / idx_tri["NIFTY_500"][entry_di]) - 1.0) * 100.0
            ms4_ret = ((idx_tri["NIFTY_MIDSML_400"][xd] / idx_tri["NIFTY_MIDSML_400"][entry_di]) - 1.0) * 100.0
            ms4_post_tax = ms4_ret * (1.0 - INDIA_STCG_RATE) if ms4_ret > 0 else ms4_ret

            trades.append({
                "si": si,
                "symbol": row_symbols[si],
                "is_delisted_stock": bool(is_delisted_row[si]),
                "entry_di": entry_di,
                "exit_di": xd,
                "entry_date": d_in,
                "exit_date": d_out,
                "entry_px": ep,
                "exit_px": xp,
                "qty": qty,
                "notional": qty * ep,
                "regime": regime_by_day[sig_t],
                "gross_ret_pct": rz.gross_ret_pct,
                "net_z_pct": rz.net_ret_pct,
                "net_u_pct": ru.net_ret_pct,
                "net_z2_pct": rz2.net_ret_pct,
                "post_tax_z_pct": post_tax_z,
                "n500_tri_same_dates_pct": n5_ret,
                "ms400_tri_same_dates_pct": ms4_ret,
                "ms400_post_tax_same_dates_pct": ms4_post_tax,
                "exit_reason": xreason,
                "is_oos": d_in >= OOS_START,
            })
            active_exits.append((xd, si))
            open_sis.add(si)
            slots_free -= 1
            opened += 1
        if opened > 0:
            entry_schedule.append((sig_t, entry_di, opened))

    if not trades:
        return {"strategy": strategy_code, "universe": universe_label, "trades_total": 0}

    # True Daily Cash-Account Portfolio Equity Curve (Rs 10L initial, recycling capital, Zerodha CNC + 20% STCG realized tax!)
    # Computes authentic Portfolio CAGR & Portfolio Daily Max Drawdown vs MidSmallcap 400 TRI & Nifty 500 TRI over [first_entry..last_exit]!
    first_di = min(t["entry_di"] for t in trades)
    last_di = max(t["exit_di"] for t in trades)
    span_len = last_di - first_di + 1
    port_eq = np.full(span_len, INIT_CAP, dtype=float)
    for t in trades:
        si = t["si"]
        edi, xdi = t["entry_di"], t["exit_di"]
        notl = t["notional"]
        # Post-cost & post-STCG terminal PnL on slot
        final_pnl = notl * (t["post_tax_z_pct"] / 100.0)
        for d in range(edi, last_di + 1):
            rel_i = d - first_di
            if d >= xdi:
                port_eq[rel_i] += final_pnl
            else:
                p_d = float(C[si, d]) if np.isfinite(C[si, d]) else t["entry_px"]
                port_eq[rel_i] += (p_d - t["entry_px"]) * t["qty"]

    pk = port_eq[0]
    port_dd = 0.0
    for v in port_eq:
        if v > pk:
            pk = v
        if pk > 0:
            port_dd = min(port_dd, ((v - pk) / pk) * 100.0)
    span_yrs = max(0.5, (cal_dates[last_di] - cal_dates[first_di]).days / 365.25)
    port_mult = max(0.01, port_eq[-1] / INIT_CAP)
    port_cagr = ((port_mult ** (1.0 / span_yrs)) - 1.0) * 100.0

    def _idx_dd_cagr(arr: np.ndarray) -> tuple[float, float]:
        sl = arr[first_di : last_di + 1]
        p0, p1 = float(sl[0]), float(sl[-1])
        cagr_i = (((p1 / p0) ** (1.0 / span_yrs)) - 1.0) * 100.0 if p0 > 0 else 0.0
        pki = p0
        ddi = 0.0
        for v in sl:
            if v > pki:
                pki = v
            if pki > 0:
                ddi = min(ddi, ((v - pki) / pki) * 100.0)
        return round(cagr_i, 2), round(ddi, 2)

    n5_cagr, n5_dd = _idx_dd_cagr(idx_tri["NIFTY_500"])
    ms4_cagr, ms4_dd = _idx_dd_cagr(idx_tri["NIFTY_MIDSML_400"])

    # 20-seed Matched Random Placebo on IDENTICAL universe, entry dates, slot counts, and holding period!
    rng = np.random.default_rng(seed_base)
    plac_z_means, plac_oos_means, plac_delist_counts = [], [], []
    for _ in range(20):
        pz, poz, pdl = [], [], 0
        for sig_t, entry_di, k_open in entry_schedule:
            pool = top250_by_day.get(sig_t)
            if pool is None or len(pool) == 0:
                continue
            picks = rng.choice(pool, size=min(k_open, len(pool)), replace=False)
            for si in picks:
                res = _resolve(int(si), entry_di)
                if not res:
                    continue
                xd, ep, xp, xrsn = res
                if xrsn == "EXIT_DELISTED" or is_delisted_row[int(si)]:
                    pdl += 1
                qty = max(1, int(SLOT_NOTIONAL // ep))
                rz = cost_z.compute_round_trip(quantity=qty, entry_price_raw=ep, exit_price_raw=xp, entry_date=cal_dates[entry_di], exit_date=cal_dates[xd], liquidity_bucket="MID_CAP")
                pz.append(rz.net_ret_pct)
                if cal_dates[entry_di] >= OOS_START:
                    poz.append(rz.net_ret_pct)
        if pz:
            plac_z_means.append(float(np.mean(pz)))
            plac_delist_counts.append(pdl)
        if poz:
            plac_oos_means.append(float(np.mean(poz)))

    z_arr = np.array([t["net_z_pct"] for t in trades], dtype=float)
    u_arr = np.array([t["net_u_pct"] for t in trades], dtype=float)
    z2_arr = np.array([t["net_z2_pct"] for t in trades], dtype=float)
    g_arr = np.array([t["gross_ret_pct"] for t in trades], dtype=float)
    is_z = np.array([t["net_z_pct"] for t in trades if not t["is_oos"]], dtype=float)
    oos_z = np.array([t["net_z_pct"] for t in trades if t["is_oos"]], dtype=float)

    # Matched-date excess vs MidSmallcap 400 TRI & Nifty 500 TRI + Ex-Top-3 Excess!
    exc_ms4_arr = np.array([t["post_tax_z_pct"] - t["ms400_post_tax_same_dates_pct"] for t in trades], dtype=float)
    exc_n5_arr = np.array([t["net_z_pct"] - t["n500_tri_same_dates_pct"] for t in trades], dtype=float)
    ex_top3_exc_ms4 = round(float(np.mean(np.sort(exc_ms4_arr)[:-3])), 4) if len(exc_ms4_arr) > 3 else None

    plac_z = round(float(np.mean(plac_z_means)), 4) if plac_z_means else None
    plac_oos_z = round(float(np.mean(plac_oos_means)), 4) if plac_oos_means else None
    emp_p_plac = round(float((sum(1 for pm in plac_z_means if pm >= float(np.mean(z_arr))) + 1) / (len(plac_z_means) + 1)), 4) if plac_z_means else None

    ep = audit_independent_episodes(
        dates=[t["entry_date"] for t in trades],
        symbols=[t["symbol"] for t in trades],
        returns_pct=[t["net_z_pct"] for t in trades],
        gap_days=max(5, horizon),
    )
    nw_t, nw_p = _newey_west_t(z_arr, max_lag=max(5, horizon // 5))
    oos_nw_t, oos_nw_p = _newey_west_t(oos_z, max_lag=max(3, horizon // 5)) if len(oos_z) >= 5 else (0.0, 1.0)
    dsr_cum = _deflated_sharpe_ratio(z_arr, n_trials=793)

    delisted_trades = [
        {"symbol": t["symbol"], "entry_date": t["entry_date"].isoformat(), "exit_date": t["exit_date"].isoformat(),
         "net_z_pct": round(t["net_z_pct"], 2), "exit_reason": t["exit_reason"]}
        for t in trades if t["is_delisted_stock"]
    ]

    reg_bd = {}
    for rg in ("BULL", "SIDEWAYS", "BEAR"):
        rt = [t["net_z_pct"] for t in trades if t["regime"] == rg]
        reg_bd[rg] = {"trades": len(rt), "avg_net_z_pct": round(float(np.mean(rt)), 3) if rt else None}

    is_m = float(np.mean(is_z)) if len(is_z) else 0.0
    oos_m = float(np.mean(oos_z)) if len(oos_z) else 0.0

    return {
        "strategy": strategy_code,
        "universe": universe_label,
        "horizon_days": horizon,
        "date_window": f"{cal_dates[first_di]}..{cal_dates[last_di]}",
        "trades_total": len(trades),
        "trades_is": len(is_z),
        "trades_oos": len(oos_z),
        "delisted_stocks_traded_count": len(delisted_trades),
        "delisted_exits_count": sum(1 for t in trades if t["exit_reason"] == "EXIT_DELISTED"),
        "delisted_trades_sample": delisted_trades[:15],
        "placebo_avg_delisted_trades_per_seed": round(float(np.mean(plac_delist_counts)), 2) if plac_delist_counts else 0.0,
        "unit_avg_trade_gross_pct": round(float(np.mean(g_arr)), 4),
        "unit_avg_trade_net_zerodha_pct": round(float(np.mean(z_arr)), 4),
        "unit_avg_trade_net_upstox_pct": round(float(np.mean(u_arr)), 4),
        "unit_avg_trade_cost2x_zerodha_pct": round(float(np.mean(z2_arr)), 4),
        "unit_avg_trade_post_tax_zerodha_pct": round(float(np.mean([t["post_tax_z_pct"] for t in trades])), 4),
        "placebo_20seed_net_zerodha_pct": plac_z,
        "excess_vs_placebo_full_pct": round(float(np.mean(z_arr)) - plac_z, 4) if plac_z is not None else None,
        "excess_vs_placebo_oos_pct": round(oos_m - plac_oos_z, 4) if plac_oos_z is not None else None,
        "placebo_empirical_p": emp_p_plac,
        "excess_vs_n500_tri_same_dates_pct": round(float(np.mean(exc_n5_arr)), 4),
        "post_tax_excess_vs_ms400_tri_same_dates_pct": round(float(np.mean(exc_ms4_arr)), 4),
        "ex_top3_post_tax_excess_vs_ms400_pct": ex_top3_exc_ms4,
        "is_net_zerodha_pct": round(is_m, 4),
        "oos_net_zerodha_pct": round(oos_m, 4),
        "oos_to_is_ratio": round(oos_m / is_m, 3) if abs(is_m) > 1e-4 else None,
        "unit_portfolio_cagr_post_tax_pct": round(port_cagr, 2),
        "unit_portfolio_max_dd_pct": round(port_dd, 2),
        "benchmark_period_n500_tri_cagr_pct": n5_cagr,
        "benchmark_period_n500_tri_max_dd_pct": n5_dd,
        "benchmark_period_ms400_tri_cagr_pct": ms4_cagr,
        "benchmark_period_ms400_tri_max_dd_pct": ms4_dd,
        "dd_diff_vs_ms400_pp": round(port_dd - ms4_dd, 2),
        "independent_blocks": ep["effective_independent_blocks"],
        "calendar_month_blocks": ep["calendar_month_blocks"]["block_count"],
        "kish_neff": ep["effective_sample_size_kish_neff"],
        "block_boot_95ci_pct": [ep["block_bootstrap_ci"].get("ci95_low_pct"), ep["block_bootstrap_ci"].get("ci95_high_pct")],
        "cluster_robust_t": ep["block_bootstrap_ci"].get("cluster_robust_t_stat"),
        "newey_west_t": nw_t,
        "newey_west_p": nw_p,
        "oos_newey_west_t": oos_nw_t,
        "dsr_cumulative_793_trials": dsr_cum,
        "regime_breakdown": reg_bd,
    }


def main() -> None:
    t0 = time.perf_counter()
    panel = build_combined_panel()

    print("\n=== [2/3] Building Current-Only vs Pure-Delisted vs Full-BhavCopy Dynamic PIT Universes ===", flush=True)
    pool_cur, br_cur, meta_cur = build_universe_pools(panel, mode="CURRENT_ONLY")
    pool_gen, br_gen, meta_gen = build_universe_pools(panel, mode="GENUINE_DELISTED")
    pool_inc, br_inc, meta_inc = build_universe_pools(panel, mode="FULL_BHAVCOPY")

    print("\n=== [3/3] Validating L1, L5, L6 (+ BW25 20D) Across All Three Universes (Exact Unchanged Rules!) ===", flush=True)
    targets = [
        ("L1_INTERMEDIATE_MOM_120_5", 60),
        ("L5_FUNDAMENTAL_INFLECTION", 60),
        ("L6_EARNINGS_DRIFT_PEAD", 60),
        ("BW25_LARGEMID_20D", 20),
    ]

    comparisons: list[dict[str, Any]] = []
    all_gen_runs: list[dict[str, Any]] = []
    all_inc_runs: list[dict[str, Any]] = []
    gd_share = meta_gen["avg_genuine_delisted_share_pct"] / 100.0

    for idx_t, (scode, h) in enumerate(targets):
        r_cur = run_strategy_on_panel(
            panel=panel, strategy_code=scode, horizon=h, universe_label="CURRENT_UNIVERSE_ONLY",
            top250_by_day=pool_cur, breadth_20d=br_cur, seed_base=25000 + idx_t * 101,
        )
        r_gen = run_strategy_on_panel(
            panel=panel, strategy_code=scode, horizon=h, universe_label="SURVIVORSHIP_INCLUSIVE_GENUINE_DELISTED",
            top250_by_day=pool_gen, breadth_20d=br_gen, seed_base=25500 + idx_t * 101,
        )
        r_inc = run_strategy_on_panel(
            panel=panel, strategy_code=scode, horizon=h, universe_label="SURVIVORSHIP_INCLUSIVE_FULL_NSE_BHAVCOPY",
            top250_by_day=pool_inc, breadth_20d=br_inc, seed_base=26000 + idx_t * 101,
        )
        all_gen_runs.append(r_gen)
        all_inc_runs.append(r_inc)

        delta_gen = {
            "net_zerodha_delta_pp": round(r_gen["unit_avg_trade_net_zerodha_pct"] - r_cur["unit_avg_trade_net_zerodha_pct"], 4),
            "placebo_delta_pp": round((r_gen["placebo_20seed_net_zerodha_pct"] or 0) - (r_cur["placebo_20seed_net_zerodha_pct"] or 0), 4),
            "excess_vs_placebo_delta_pp": round((r_gen["excess_vs_placebo_full_pct"] or 0) - (r_cur["excess_vs_placebo_full_pct"] or 0), 4),
            "oos_excess_vs_placebo_delta_pp": round((r_gen["excess_vs_placebo_oos_pct"] or 0) - (r_cur["excess_vs_placebo_oos_pct"] or 0), 4),
            "portfolio_cagr_delta_pp": round(r_gen["unit_portfolio_cagr_post_tax_pct"] - r_cur["unit_portfolio_cagr_post_tax_pct"], 2),
            "portfolio_max_dd_delta_pp": round(r_gen["unit_portfolio_max_dd_pct"] - r_cur["unit_portfolio_max_dd_pct"], 2),
            "genuine_delisted_stocks_traded": r_gen["delisted_stocks_traded_count"],
        }
        delta_full = {
            "net_zerodha_delta_pp": round(r_inc["unit_avg_trade_net_zerodha_pct"] - r_cur["unit_avg_trade_net_zerodha_pct"], 4),
            "placebo_delta_pp": round((r_inc["placebo_20seed_net_zerodha_pct"] or 0) - (r_cur["placebo_20seed_net_zerodha_pct"] or 0), 4),
            "excess_vs_placebo_delta_pp": round((r_inc["excess_vs_placebo_full_pct"] or 0) - (r_cur["excess_vs_placebo_full_pct"] or 0), 4),
            "oos_excess_vs_placebo_delta_pp": round((r_inc["excess_vs_placebo_oos_pct"] or 0) - (r_cur["excess_vs_placebo_oos_pct"] or 0), 4),
            "portfolio_cagr_delta_pp": round(r_inc["unit_portfolio_cagr_post_tax_pct"] - r_cur["unit_portfolio_cagr_post_tax_pct"], 2),
            "portfolio_max_dd_delta_pp": round(r_inc["unit_portfolio_max_dd_pct"] - r_cur["unit_portfolio_max_dd_pct"], 2),
            "genuine_delisted_stocks_traded": r_inc["delisted_stocks_traded_count"],
        }

        # Honest XBRL delisted-data limitation disclosure + worst-case stress bound for fundamental strategies L5 & L6!
        xbrl_stress = None
        if scode in ("L1_INTERMEDIATE_MOM_120_5", "BW25_LARGEMID_20D"):
            xbrl_note = (
                "PRICE-ONLY SIGNAL: 100% survivorship-inclusive across all reconstructed genuine delisted/merged NSE BhavCopy stocks (no XBRL required)."
            )
        else:
            obs_net = r_gen["unit_avg_trade_net_zerodha_pct"]
            obs_plac = r_gen["placebo_20seed_net_zerodha_pct"] or 0.0
            # Stress 1: Missing-XBRL delisted share (~gd_share) enters at same trigger rate and suffers -10% avg 60D return
            # Stress 2: Extreme distress bound: missing-XBRL delisted share suffers -25% avg 60D return
            stress_net_m10 = (1.0 - gd_share) * obs_net + gd_share * (-10.0)
            stress_net_m25 = (1.0 - gd_share) * obs_net + gd_share * (-25.0)
            xbrl_stress = {
                "genuine_delisted_share_in_top250_pct": meta_gen["avg_genuine_delisted_share_pct"],
                "distinct_genuine_delisted_in_top250": meta_gen["distinct_genuine_delisted_entering_top250"],
                "genuine_delisted_with_pit_xbrl_in_db": panel["delisted_fin_cos_mapped"],
                "stress_minus10pct_delisted_60d_net_pct": round(stress_net_m10, 3),
                "stress_minus10pct_excess_vs_placebo_pct": round(stress_net_m10 - obs_plac, 3),
                "stress_minus25pct_delisted_60d_net_pct": round(stress_net_m25, 3),
                "stress_minus25pct_excess_vs_placebo_pct": round(stress_net_m25 - obs_plac, 3),
            }
            xbrl_note = (
                f"PARTIAL FUNDAMENTAL COVERAGE ON DELISTED STOCKS: Price & liquidity universe is 100% survivorship-inclusive "
                f"(genuine delisted share = {meta_gen['avg_genuine_delisted_share_pct']:.2f}% of Top-250/day, "
                f"{meta_gen['distinct_genuine_delisted_entering_top250']} distinct liquid delisted stocks), "
                f"and matched random placebos include all of them. However, only {panel['delisted_fin_cos_mapped']} genuine delisted "
                f"companies have PIT quarterly XBRL filings in PostgreSQL ({panel['delisted_fin_rows_mapped']} rows). "
                f"Under a severe -25% distress stress on the missing-XBRL delisted share, stressed excess vs placebo = "
                f"{xbrl_stress['stress_minus25pct_excess_vs_placebo_pct']:+.2f}%."
            )

        comparisons.append({
            "strategy": scode,
            "horizon_days": h,
            "current_universe_only": r_cur,
            "survivorship_inclusive_genuine_delisted": r_gen,
            "survivorship_inclusive_full_bhavcopy": r_inc,
            "survivorship_bias_delta_genuine_delisted": delta_gen,
            "survivorship_bias_delta_full_bhavcopy": delta_full,
            "xbrl_delisted_stress_bound": xbrl_stress,
            "xbrl_delisted_coverage_disclosure": xbrl_note,
        })
        print(
            f"  [{scode:26s}]\n"
            f"    CUR  : N={r_cur['trades_total']:3d} | NetZ={r_cur['unit_avg_trade_net_zerodha_pct']:+.2f}% vsP={r_cur['excess_vs_placebo_full_pct']:+.2f}% (OOSvsP={r_cur['excess_vs_placebo_oos_pct']:+.2f}%) | CAGR={r_cur['unit_portfolio_cagr_post_tax_pct']:+.2f}% DD={r_cur['unit_portfolio_max_dd_pct']:.1f}%\n"
            f"    GEN  : N={r_gen['trades_total']:3d} (GenDelTr={r_gen['delisted_stocks_traded_count']:2d}) | NetZ={r_gen['unit_avg_trade_net_zerodha_pct']:+.2f}% vsP={r_gen['excess_vs_placebo_full_pct']:+.2f}% (OOSvsP={r_gen['excess_vs_placebo_oos_pct']:+.2f}%) | ExTop3vsMS400={r_gen['ex_top3_post_tax_excess_vs_ms400_pct']:+.2f}% | CAGR={r_gen['unit_portfolio_cagr_post_tax_pct']:+.2f}% DD={r_gen['unit_portfolio_max_dd_pct']:.1f}% | NWt={r_gen['newey_west_t']:+.2f} DSR={r_gen['dsr_cumulative_793_trials']:.2f}\n"
            f"    FULL : N={r_inc['trades_total']:3d} (GenDelTr={r_inc['delisted_stocks_traded_count']:2d}) | NetZ={r_inc['unit_avg_trade_net_zerodha_pct']:+.2f}% vsP={r_inc['excess_vs_placebo_full_pct']:+.2f}% (OOSvsP={r_inc['excess_vs_placebo_oos_pct']:+.2f}%) | ExTop3vsMS400={r_inc['ex_top3_post_tax_excess_vs_ms400_pct']:+.2f}% | CAGR={r_inc['unit_portfolio_cagr_post_tax_pct']:+.2f}% DD={r_inc['unit_portfolio_max_dd_pct']:.1f}% | NWt={r_inc['newey_west_t']:+.2f} DSR={r_inc['dsr_cumulative_793_trials']:.2f}",
            flush=True,
        )

    # BH-FDR across the 4 survivorship-inclusive re-tests
    p_vals_gen = [float(r["newey_west_p"]) if r["unit_avg_trade_net_zerodha_pct"] > 0 else 1.0 for r in all_gen_runs]
    qs_gen = _benjamini_hochberg_q(p_vals_gen)
    p_vals_inc = [float(r["newey_west_p"]) if r["unit_avg_trade_net_zerodha_pct"] > 0 else 1.0 for r in all_inc_runs]
    qs_inc = _benjamini_hochberg_q(p_vals_inc)
    for comp, qg, qi in zip(comparisons, qs_gen, qs_inc):
        comp["survivorship_inclusive_genuine_delisted"]["bh_fdr_q_batch"] = qg
        comp["survivorship_inclusive_full_bhavcopy"]["bh_fdr_q_batch"] = qi

    # Evaluate Advisor A's explicit L6 delisted-rerun kill-switch (must pass BOTH Genuine-Delisted AND Full-BhavCopy!)
    l6_comp = next(c for c in comparisons if c["strategy"] == "L6_EARNINGS_DRIFT_PEAD")
    l6_gen = l6_comp["survivorship_inclusive_genuine_delisted"]
    l6_inc = l6_comp["survivorship_inclusive_full_bhavcopy"]
    l6_stress = l6_comp["xbrl_delisted_stress_bound"]
    l6_kill_switch_triggered = bool(
        (l6_gen["excess_vs_placebo_full_pct"] or 0.0) <= 0.0
        or (l6_gen["excess_vs_placebo_oos_pct"] or 0.0) <= 0.0
        or (l6_inc["excess_vs_placebo_full_pct"] or 0.0) <= 0.0
        or (l6_inc["excess_vs_placebo_oos_pct"] or 0.0) <= 0.0
        or l6_gen["newey_west_t"] < 2.0
        or (l6_stress and l6_stress["stress_minus25pct_excess_vs_placebo_pct"] <= 0.0)
    )
    l6_forward_decision = (
        "STOP_FORWARD_TEST_DELISTED_KILL_SWITCH"
        if l6_kill_switch_triggered
        else "PROCEED_WITH_LOCKED_PAPER_FORWARD_TEST_BEFORE_2027_01_08"
    )

    out = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "sealed_holdout_uses": 0,
        "sealed_holdout_untouched": "2026-07-01..2026-12-28 (ZERO ACCESS)",
        "panel_stats": {
            "active_db_stocks": panel["n_act"],
            "genuine_delisted_or_merged_stocks": panel["n_gen_del"],
            "recent_active_ipo_or_stitched_stocks": panel["n_rec_ipo"],
            "stitched_split_isin_handoffs": panel["stitched_split_handoffs"],
            "total_full_bhavcopy_stocks": panel["n_tot"],
            "trading_sessions": panel["n_days"],
            "genuine_delisted_with_pit_xbrl_financials": panel["delisted_fin_cos_mapped"],
            "genuine_delisted_pit_xbrl_rows": panel["delisted_fin_rows_mapped"],
            "universe_pool_meta": {"current_only": meta_cur, "genuine_delisted": meta_gen, "full_bhavcopy": meta_inc},
        },
        "l6_delisted_kill_switch_assessment": {
            "kill_switch_triggered": l6_kill_switch_triggered,
            "decision": l6_forward_decision,
            "l6_genuine_delisted_trades": l6_gen["trades_total"],
            "l6_genuine_delisted_excess_vs_placebo_pct": l6_gen["excess_vs_placebo_full_pct"],
            "l6_genuine_delisted_oos_excess_vs_placebo_pct": l6_gen["excess_vs_placebo_oos_pct"],
            "l6_full_bhavcopy_excess_vs_placebo_pct": l6_inc["excess_vs_placebo_full_pct"],
            "l6_full_bhavcopy_oos_excess_vs_placebo_pct": l6_inc["excess_vs_placebo_oos_pct"],
            "l6_xbrl_minus25pct_stress_excess_vs_placebo_pct": l6_stress["stress_minus25pct_excess_vs_placebo_pct"] if l6_stress else None,
            "l6_genuine_delisted_ex_top3_vs_ms400_pct": l6_gen["ex_top3_post_tax_excess_vs_ms400_pct"],
            "l6_genuine_delisted_portfolio_dd_vs_ms400_pp": l6_gen["dd_diff_vs_ms400_pp"],
            "note": (
                "L6 remains strictly WATCH (N < 100 historical floor and sparse delisted XBRL coverage -> ZERO real money). "
                "Even under a severe -25% distress stress on the missing-XBRL delisted share of the Top-250 pool, "
                "check whether excess remains positive before starting the locked prospective paper forward test."
            ),
        },
        "comparisons": comparisons,
    }
    OUT_JSON.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    print(f"\n>>> L6 DELISTED KILL-SWITCH DECISION: {l6_forward_decision} <<<", flush=True)
    print(f"DONE in {time.perf_counter()-t0:.1f}s -> {OUT_JSON}", flush=True)


if __name__ == "__main__":
    main()
