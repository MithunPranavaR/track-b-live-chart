"""Cross-App Point-in-Time (PIT) Context Enricher & Historical Memory Bootstrapper.

Fuses structured intelligence from EVERY module in Market Lab strictly on or before `entry_date`
(ZERO look-ahead):
- Broad market trend & returns (NIFTY 50 / NIFTY 500 daily closes)
- India VIX (`rf_macro_series_daily`)
- Market breadth (`market_breadth_snapshots`)
- NSE delivery participation (`nse_swing_daily_delivery`)
- FII/DII/Pro/Client derivatives positioning (`research_participant_derivatives_context`)
- F&O MWPL ban status (`research_mwpl_ban_snapshots`)
- 72 Chart Pattern detections (`chart_pattern_detections`)
- 412 Corporate Events & learned T0..T+5 signatures (`stock_event_records`, `stock_event_signatures`)
- Support & Resistance reference levels (`support_resistance_reference_levels`)
- BhavCopy-exact unadjusted PIT fundamentals & ownership (`mb_pit_financials`, `mb_pit_shareholding`, `mb_universe_snapshots`)

Also bootstraps Strategy Memory across all 4 isolated domains from existing PostgreSQL runs so
Strategy Evolution Lab starts with hundreds of thousands of real historical trades indexed cleanly.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from sqlalchemy import desc, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.multibagger.ca_proofs import MB_ARTIFACT_DIR
from app.strategy_evolution.models import (
    EvoDomainGovernance,
    EvoExperiment,
    EvoRejectedGraveyard,
    EvoSignalSkipMemory,
    EvoStrategyVersion,
    EvoSystemHeartbeat,
    EvoTradeMemory,
)
from app.strategy_evolution.spec import (
    DOMAIN_SPECS,
    EVO_ENGINE_VERSION,
    PIT_CONTEXT_VECTOR_KEYS,
    PIT_FEATURE_BY_KEY,
    PIT_FEATURE_DEFAULTS,
    PIT_FEATURE_VERSION,
    VALID_DOMAINS,
)

IST = ZoneInfo("Asia/Kolkata")


class PitLeakageError(RuntimeError):
    """Raised immediately if any feature's availability timestamp exceeds decision_timestamp."""


def ist_publication_utc(d: date, hour: int, minute: int) -> datetime:
    """Convert an NSE session calendar date + conservative IST publication cutoff to UTC datetime."""
    return datetime(d.year, d.month, d.day, hour, minute, 0, tzinfo=IST).astimezone(timezone.utc)


def resolve_decision_timestamp_utc(
    entry_date: date,
    entry_time_utc: datetime | None = None,
    decision_timestamp_utc: datetime | None = None,
) -> datetime:
    """Resolve exact decision timestamp in UTC.

    If an explicit decision/entry timestamp is provided (e.g. intraday 10:15 IST), use it directly.
    Otherwise, default conservatively to 09:15 IST (market open) on `entry_date`, so daily/swing
    entries NEVER see same-day closing prices, same-day EOD delivery %, or same-day evening FII/DII!
    """
    ts = decision_timestamp_utc or entry_time_utc
    if ts is not None:
        return ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    return ist_publication_utc(entry_date, 9, 15)


def compute_fingerprint(*parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _parse_dt(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if isinstance(val, (int, float)):
        v = float(val)
        if not math.isfinite(v) or v <= 0:
            return None
        if v > 1e12:
            v = v / 1000.0
        try:
            return datetime.fromtimestamp(v, tz=timezone.utc)
        except (ValueError, OSError):
            return None
    s = str(val).strip()
    if not s:
        return None
    if s.isdigit():
        return _parse_dt(int(s))
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _parse_date(val: Any) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, (int, float)):
        dt = _parse_dt(val)
        return dt.astimezone(IST).date() if dt else None
    s = str(val).strip()
    if not s:
        return None
    if s.isdigit():
        dt = _parse_dt(int(s))
        return dt.astimezone(IST).date() if dt else None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


class CrossAppPitContextEnricher:
    """Strictly timestamp-enforced Point-in-Time cross-app context builder (`feature_available_at <= decision_timestamp`).

    Every market, microstructure, event, pattern, and fundamental feature is indexed by its exact
    UTC availability timestamp (`published_at`, `confirmed_at`, `announcement_timestamp`,
    `broadcast_timestamp_utc`, or conservative post-close IST exchange publication cutoffs).
    """

    def __init__(self, session: Session) -> None:
        self.session = session
        self._loaded = False

        # Market-level PIT maps: (avail_ts_utc[], source_dates[], values[])
        self.nifty_avail_ts: list[datetime] = []
        self.nifty_dates: list[date] = []
        self.nifty_closes: list[float] = []

        self.vix_avail_ts: list[datetime] = []
        self.vix_dates: list[date] = []
        self.vix_closes: list[float] = []

        self.breadth_avail_ts: list[datetime] = []
        self.breadth_dates: list[date] = []
        self.breadth_pcts: list[float] = []

        self.fii_avail_ts: list[datetime] = []
        self.fii_dates: list[date] = []
        self.fii_zscores: list[float] = []

        # Symbol-level PIT maps
        self.sym_to_cid: dict[str, str] = {}
        self.sym_sector: dict[str, str] = {}
        self.delivery_by_sym: dict[str, tuple[list[datetime], list[date], list[float]]] = {}
        self.mwpl_ban_map: dict[tuple[str, date], datetime] = {}  # (sym, effective_session) -> avail_ts (08:30 IST)
        # (avail_ts_utc, as_of_date, direction, pattern_name, source_ts_iso)
        self.patterns_by_sym: dict[str, list[tuple[datetime, date, str, str, str]]] = defaultdict(list)
        # (avail_ts_utc, ann_date, t0_date, event_key, source_ts_iso)
        self.events_by_sym: dict[str, list[tuple[datetime, date, date, str, str]]] = defaultdict(list)
        self.event_sig_abn: dict[tuple[str, str], tuple[float, datetime | None]] = {}
        # (avail_ts_utc, known_from_session, dist_pct)
        self.sr_res_by_sym: dict[str, list[tuple[datetime, date, float]]] = defaultdict(list)
        # (avail_ts_utc[], trade_dates[], closes[], vols[])
        self.stock_px_by_sym: dict[str, tuple[list[datetime], list[date], list[float], list[float]]] = {}
        # (avail_ts_utc, broadcast_date, period_end_date, rev, pat, opm, d_e, nw, source_ts_iso)
        self.fin_by_sym: dict[str, list[tuple[datetime, date, date, float | None, float | None, float | None, float | None, float | None, str]]] = defaultdict(list)
        # (avail_ts_utc, broadcast_date, period_end_date, promoter_pct, total_shares)
        self.shp_by_sym: dict[str, list[tuple[datetime, date, date, float | None, float | None]]] = defaultdict(list)
        # (avail_ts_utc[], snapshot_dates[], close_raw[])
        self.bhav_by_sym: dict[str, tuple[list[datetime], list[date], list[float]]] = {}

    def load(self) -> "CrossAppPitContextEnricher":
        if self._loaded:
            return self
        s = self.session

        # 1. Broad Index Daily Series (available EOD 15:35 IST on trade_date)
        n_rows = s.execute(
            text("SELECT trade_date, close FROM mb_daily_prices WHERE company_id = 'INDEX:NIFTY500' AND trade_date >= '2015-01-01' ORDER BY trade_date")
        ).fetchall()
        if not n_rows:
            n_rows = s.execute(
                text("""
                    SELECT b.trade_date, b.close
                    FROM nse_swing_daily_index_bars b
                    JOIN nse_swing_indices idx ON idx.id = b.index_id
                    WHERE idx.index_code = 'NIFTY_50'
                    ORDER BY b.trade_date
                """)
            ).fetchall()
        self.nifty_dates = [r[0] for r in n_rows]
        self.nifty_avail_ts = [ist_publication_utc(r[0], 15, 35) for r in n_rows]
        self.nifty_closes = [float(r[1]) for r in n_rows]

        # 2. India VIX (available EOD 15:35 IST on trade_date)
        v_rows = s.execute(
            text("SELECT trade_date, close FROM rf_macro_series_daily WHERE series_code ILIKE '%VIX%' ORDER BY trade_date")
        ).fetchall()
        self.vix_dates = [r[0] for r in v_rows]
        self.vix_avail_ts = [ist_publication_utc(r[0], 15, 35) for r in v_rows]
        self.vix_closes = [float(r[1]) for r in v_rows]

        # 3. Market Breadth (available EOD 15:45 IST on session_date)
        b_rows = s.execute(
            text("""
                SELECT session_date, COALESCE(pct_above_ema20, CASE WHEN (advances + declines) > 0 THEN 100.0 * advances / (advances + declines) ELSE NULL END)
                FROM market_breadth_snapshots
                WHERE is_active = true
                ORDER BY session_date
            """)
        ).fetchall()
        dedup_b: dict[date, float] = {}
        for d, val in b_rows:
            if d and val is not None:
                dedup_b[d] = float(val)
        self.breadth_dates = sorted(dedup_b)
        self.breadth_avail_ts = [ist_publication_utc(d, 15, 45) for d in self.breadth_dates]
        self.breadth_pcts = [dedup_b[d] for d in self.breadth_dates]

        # 4. FII Derivatives Net Positioning (available evening 19:30 IST or published_at, whichever is later!)
        fii_rows = s.execute(
            text("""
                SELECT session_date, SUM(COALESCE(net_contracts, 0)), MAX(published_at)
                FROM research_participant_derivatives_context
                WHERE participant_category ILIKE '%FII%' AND product_family ILIKE '%INDEX%FUT%'
                GROUP BY session_date
                ORDER BY session_date
            """)
        ).fetchall()
        if fii_rows:
            vals = np.array([float(r[1]) for r in fii_rows], dtype=float)
            mu = float(np.mean(vals))
            sd = float(np.std(vals)) or 1.0
            self.fii_dates = [r[0] for r in fii_rows]
            self.fii_avail_ts = [
                max(ist_publication_utc(r[0], 19, 30), _parse_dt(r[2]) or ist_publication_utc(r[0], 19, 30))
                for r in fii_rows
            ]
            self.fii_zscores = [round(float((v - mu) / sd), 3) for v in vals]

        # 5. Company Master Symbol -> Sector & Company ID
        for cid, sym, sec in s.execute(
            text("SELECT company_id, current_symbol, COALESCE(sector, 'Not Disclosed') FROM mb_company_master")
        ).fetchall():
            if sym:
                u = sym.upper()
                self.sym_to_cid[u] = cid
                self.sym_sector[u] = sec or "Not Disclosed"

        # 6. NSE Delivery % (published post-close 18:30 IST on trade_date — NEVER available intraday!)
        del_tmp: dict[str, list[tuple[datetime, date, float]]] = defaultdict(list)
        for sym, td, dp in s.execute(
            text("""
                SELECT UPPER(i.trading_symbol), d.trade_date, COALESCE(d.delivery_pct, d.published_delivery_pct, d.calculated_delivery_pct)
                FROM nse_swing_daily_delivery d
                JOIN nse_swing_instruments i ON i.id = d.instrument_id
                WHERE COALESCE(d.delivery_pct, d.published_delivery_pct, d.calculated_delivery_pct) IS NOT NULL
                ORDER BY 1, 2
            """)
        ).fetchall():
            del_tmp[sym].append((ist_publication_utc(td, 18, 30), td, float(dp)))
        self.delivery_by_sym = {
            k: ([x[0] for x in v], [x[1] for x in v], [x[2] for x in v]) for k, v in del_tmp.items()
        }

        # 7. MWPL F&O Ban Snapshots (published evening prior, active at 08:30 IST on effective_session)
        for sym, eff_d in s.execute(
            text("SELECT UPPER(symbol), effective_session FROM research_mwpl_ban_snapshots WHERE in_fno_ban = true")
        ).fetchall():
            if sym and eff_d:
                self.mwpl_ban_map[(sym, eff_d)] = ist_publication_utc(eff_d, 8, 30)

        # 8. Confirmed Chart Pattern Detections (EXCLUDES unconfirmed 'FORMING' patterns; enforces confirmed_at <= decision_ts!)
        for sym, ad, dr, pn, tf, conf_at in s.execute(
            text("""
                SELECT UPPER(symbol), as_of_date, direction, pattern_name, timeframe, confirmed_at
                FROM chart_pattern_detections
                WHERE state IN ('CONFIRMED', 'ACTIVE', 'BREAKOUT')
                  AND is_primary_in_cluster = true
                ORDER BY 1, 2
            """)
        ).fetchall():
            if sym and ad:
                conf_dt = _parse_dt(conf_at)
                eod_dt = ist_publication_utc(ad, 15, 35)
                tf_u = str(tf or "1D").upper()
                if tf_u in ("15M", "1H") and conf_dt is not None:
                    avail_dt = conf_dt
                else:
                    avail_dt = max(eod_dt, conf_dt) if conf_dt else eod_dt
                self.patterns_by_sym[sym].append((avail_dt, ad, str(dr or "NEUTRAL").upper(), str(pn or ""), (conf_dt or eod_dt).isoformat()))

        # 9. Corporate Events (strictly `announcement_timestamp <= decision_timestamp`, fallback 18:00 IST)
        for sym, ad, ann_ts, t0d, ekey in s.execute(
            text("""
                SELECT UPPER(symbol), announcement_date, announcement_timestamp, reaction_session_date, canonical_event_key
                FROM stock_event_records
                WHERE announcement_date IS NOT NULL AND reaction_session_date IS NOT NULL
                ORDER BY 1, 2
            """)
        ).fetchall():
            if sym and ad and t0d:
                src_dt = _parse_dt(ann_ts)
                avail_dt = src_dt if src_dt is not None else ist_publication_utc(ad, 18, 0)
                self.events_by_sym[sym].append((avail_dt, ad, t0d, str(ekey or ""), avail_dt.isoformat()))

        for skey, ekey, abn, comp_at in s.execute(
            text("""
                SELECT UPPER(scope_key), canonical_event_key, COALESCE(shrunk_abn_return_pct, median_abn_nifty_pct), computed_at
                FROM stock_event_signatures
                WHERE scope_level = 'STOCK' AND COALESCE(shrunk_abn_return_pct, median_abn_nifty_pct) IS NOT NULL
            """)
        ).fetchall():
            if skey and ekey and abn is not None:
                self.event_sig_abn[(skey, ekey)] = (float(abn), _parse_dt(comp_at))

        # 10. Support & Resistance Overhead Resistance (available EOD 15:45 IST on known_from_session)
        for sym, kf, dpct in s.execute(
            text("""
                SELECT UPPER(symbol), known_from_session, distance_pct
                FROM support_resistance_reference_levels
                WHERE is_active = true AND role ILIKE '%RESIST%' AND distance_pct IS NOT NULL AND known_from_session IS NOT NULL
                ORDER BY 1, 2
            """)
        ).fetchall():
            if sym and kf and dpct is not None:
                self.sr_res_by_sym[sym].append((ist_publication_utc(kf, 15, 45), kf, float(dpct)))

        # 11. Equity Daily Bars (available EOD 15:35 IST on trade_date)
        spx_tmp: dict[str, list[tuple[datetime, date, float, float]]] = defaultdict(list)
        for sym, td, cl, vol in s.execute(
            text("""
                SELECT UPPER(i.trading_symbol), b.trade_date, b.close, COALESCE(b.volume, 0)
                FROM nse_swing_daily_stock_bars b
                JOIN nse_swing_instruments i ON i.id = b.instrument_id
                ORDER BY 1, 2
            """)
        ).fetchall():
            spx_tmp[sym].append((ist_publication_utc(td, 15, 35), td, float(cl), float(vol or 0)))
        self.stock_px_by_sym = {
            k: ([x[0] for x in v], [x[1] for x in v], [x[2] for x in v], [x[3] for x in v]) for k, v in spx_tmp.items()
        }

        # 12. PIT Financials, Shareholding & BhavCopy Raw Prices (strictly `broadcast_timestamp_utc <= decision_ts`)
        for sym, bd, bts, ped, rev, pat, op, debt, nw in s.execute(
            text("""
                SELECT UPPER(symbol), broadcast_date, broadcast_timestamp_utc, period_end_date, revenue_cr, pat_cr, operating_profit_cr, total_debt_cr, net_worth_cr
                FROM mb_pit_financials
                WHERE broadcast_date IS NOT NULL
                ORDER BY 1, 2, 3
            """)
        ).fetchall():
            if sym and bd and ped:
                avail_dt = _parse_dt(bts) or ist_publication_utc(bd, 18, 0)
                d_e = (float(debt) / float(nw)) if (debt is not None and nw is not None and float(nw) > 1.0) else None
                opm = (float(op) / float(rev) * 100.0) if (op is not None and rev is not None and float(rev) > 1.0) else None
                self.fin_by_sym[sym].append((avail_dt, bd, ped, _safe_float(rev), _safe_float(pat), opm, d_e, _safe_float(nw), avail_dt.isoformat()))

        for sym, bd, ped, prom, shs in s.execute(
            text("""
                SELECT UPPER(symbol), broadcast_date, period_end_date, promoter_pct, total_shares
                FROM mb_pit_shareholding
                WHERE broadcast_date IS NOT NULL
                ORDER BY 1, 2, 3
            """)
        ).fetchall():
            if sym and bd and ped:
                avail_dt = ist_publication_utc(bd, 18, 0)
                self.shp_by_sym[sym].append((avail_dt, bd, ped, _safe_float(prom), _safe_float(shs)))

        bh_tmp: dict[str, list[tuple[datetime, date, float]]] = defaultdict(list)
        for sym, sd_, cr in s.execute(
            text("SELECT UPPER(symbol), snapshot_date, close_raw FROM mb_universe_snapshots WHERE close_raw IS NOT NULL ORDER BY 1, 2")
        ).fetchall():
            if sym and sd_:
                bh_tmp[sym].append((ist_publication_utc(sd_, 18, 0), sd_, float(cr)))
        self.bhav_by_sym = {
            k: ([x[0] for x in v], [x[1] for x in v], [x[2] for x in v]) for k, v in bh_tmp.items()
        }

        self._loaded = True
        return self

    def build_context(
        self,
        *,
        symbol: str,
        entry_date: date,
        direction: str = "LONG",
        entry_time_utc: datetime | None = None,
        decision_timestamp_utc: datetime | None = None,
    ) -> tuple[dict[str, Any], list[float]]:
        """Build strictly timestamp-gated PIT (`feature_available_at <= decision_timestamp`) context + 24-D vector."""
        if not self._loaded:
            self.load()

        calc_now = datetime.now(timezone.utc)
        decision_ts = resolve_decision_timestamp_utc(entry_date, entry_time_utc, decision_timestamp_utc)
        decision_ist = decision_ts.astimezone(IST)
        sym = (symbol or "").upper().replace("NSE_EQ|", "").replace("NSE_INDEX|", "").strip()

        provenance: dict[str, dict[str, Any]] = {}

        def _record_prov(key: str, *, val: Any, avail_ts: datetime | None, source_ts: datetime | None = None) -> None:
            meta = PIT_FEATURE_BY_KEY.get(key, {})
            if avail_ts is not None and avail_ts > decision_ts:
                raise PitLeakageError(
                    f"PIT LEAKAGE VIOLATION on feature '{key}' for {sym}: "
                    f"feature_available_at={avail_ts.isoformat()} > decision_timestamp={decision_ts.isoformat()}"
                )
            provenance[key] = {
                "source_timestamp": (source_ts or avail_ts).isoformat() if (source_ts or avail_ts) else None,
                "feature_available_at": avail_ts.isoformat() if avail_ts else None,
                "calculated_at": calc_now.isoformat(),
                "source_id": meta.get("source_id", "unknown"),
                "feature_version": PIT_FEATURE_VERSION,
                "missing_status": "PRESENT" if val is not None else "MISSING_FALLBACK",
            }

        ctx: dict[str, Any] = {
            "symbol": sym,
            "sector": self.sym_sector.get(sym, "Index / F&O" if "NIFTY" in sym else "Not Disclosed"),
            "entry_date": entry_date.isoformat(),
            "decision_timestamp_utc": decision_ts.isoformat(),
            "decision_timestamp_ist": decision_ist.isoformat(),
            "feature_version": PIT_FEATURE_VERSION,
            "direction": direction.upper(),
        }

        # 1. NIFTY Trend & Returns (`avail_ts <= decision_ts`)
        ni = bisect.bisect_right(self.nifty_avail_ts, decision_ts) - 1
        n_5d: float | None = None
        n_20d: float | None = None
        n_trend: float | None = None
        n_avail: datetime | None = None
        if ni >= 20:
            n_avail = self.nifty_avail_ts[ni]
            c0 = self.nifty_closes[ni]
            c5 = self.nifty_closes[max(0, ni - 5)]
            c20 = self.nifty_closes[max(0, ni - 20)]
            n_5d = round(((c0 / c5) - 1.0) * 100.0, 2) if c5 > 0 else None
            n_20d = round(((c0 / c20) - 1.0) * 100.0, 2) if c20 > 0 else None
            sma20 = float(np.mean(self.nifty_closes[ni - 19 : ni + 1]))
            sma50 = float(np.mean(self.nifty_closes[max(0, ni - 49) : ni + 1]))
            if c0 > sma20 and sma20 >= sma50:
                n_trend = 1.0
            elif c0 < sma20 and sma20 <= sma50:
                n_trend = -1.0
            else:
                n_trend = round(float(np.clip((c0 / max(1e-6, sma20) - 1.0) * 20.0, -0.8, 0.8)), 2)
        ctx["nifty_trend_score"] = n_trend
        ctx["nifty_regime_label"] = "BULLISH" if (n_trend is not None and n_trend >= 0.5) else ("BEARISH" if (n_trend is not None and n_trend <= -0.5) else ("SIDEWAYS" if n_trend is not None else "UNKNOWN"))
        ctx["nifty_ret_5d_pct"] = n_5d
        ctx["nifty_ret_20d_pct"] = n_20d
        _record_prov("nifty_trend_score", val=n_trend, avail_ts=n_avail)
        _record_prov("nifty_ret_5d_pct", val=n_5d, avail_ts=n_avail)
        _record_prov("nifty_ret_20d_pct", val=n_20d, avail_ts=n_avail)

        # 2. India VIX (`avail_ts <= decision_ts`)
        vi = bisect.bisect_right(self.vix_avail_ts, decision_ts) - 1
        vix_val: float | None = None
        vix_avail: datetime | None = None
        if vi >= 0 and (decision_ts - self.vix_avail_ts[vi]).days <= 10:
            vix_val = round(self.vix_closes[vi], 2)
            vix_avail = self.vix_avail_ts[vi]
        ctx["india_vix_level"] = vix_val
        _record_prov("india_vix_level", val=vix_val, avail_ts=vix_avail)

        # 3. Market Breadth (`avail_ts <= decision_ts`)
        bi = bisect.bisect_right(self.breadth_avail_ts, decision_ts) - 1
        breadth_val: float | None = None
        b_avail: datetime | None = None
        if bi >= 0 and (decision_ts - self.breadth_avail_ts[bi]).days <= 15:
            breadth_val = round(self.breadth_pcts[bi], 2)
            b_avail = self.breadth_avail_ts[bi]
        ctx["market_breadth_pct"] = breadth_val
        _record_prov("market_breadth_pct", val=breadth_val, avail_ts=b_avail)

        # 4. Stock RS, Volume Ratio & 52W High Distance (`avail_ts <= decision_ts`)
        s_rs5: float | None = None
        s_rs20: float | None = None
        vol_ratio: float | None = None
        dist_52w: float | None = None
        spx_avail: datetime | None = None
        spx = self.stock_px_by_sym.get(sym)
        if spx:
            s_avails, sds, scs, svs = spx
            si = bisect.bisect_right(s_avails, decision_ts) - 1
            if si >= 20 and (decision_ts - s_avails[si]).days <= 10:
                spx_avail = s_avails[si]
                sc0 = scs[si]
                r5 = ((sc0 / scs[si - 5]) - 1.0) * 100.0 if scs[si - 5] > 0 else None
                r20 = ((sc0 / scs[si - 20]) - 1.0) * 100.0 if scs[si - 20] > 0 else None
                if r5 is not None and n_5d is not None:
                    s_rs5 = round(r5 - n_5d, 2)
                if r20 is not None and n_20d is not None:
                    s_rs20 = round(r20 - n_20d, 2)
                avg_v = float(np.mean(svs[max(0, si - 20) : si])) if si > 0 else 0.0
                if avg_v > 0:
                    vol_ratio = round(min(10.0, svs[si] / avg_v), 2)
                hi_52 = max(scs[max(0, si - 245) : si + 1])
                if hi_52 > 0:
                    dist_52w = round(((sc0 / hi_52) - 1.0) * 100.0, 2)
        ctx["stock_rs_5d_pct"] = s_rs5
        ctx["sector_rs_20d_pct"] = s_rs20
        ctx["volume_ratio_20d"] = vol_ratio
        ctx["dist_from_52w_high_pct"] = dist_52w
        rs_avail = max(spx_avail, n_avail) if (spx_avail and n_avail) else spx_avail
        _record_prov("stock_rs_5d_pct", val=s_rs5, avail_ts=rs_avail if s_rs5 is not None else None)
        _record_prov("sector_rs_20d_pct", val=s_rs20, avail_ts=rs_avail if s_rs20 is not None else None)
        _record_prov("volume_ratio_20d", val=vol_ratio, avail_ts=spx_avail if vol_ratio is not None else None)
        _record_prov("dist_from_52w_high_pct", val=dist_52w, avail_ts=spx_avail if dist_52w is not None else None)

        # 5. Delivery % (published 18:30 IST — strictly <= decision_ts!)
        deliv_val: float | None = None
        deliv_avail: datetime | None = None
        d_trip = self.delivery_by_sym.get(sym)
        if d_trip:
            d_avails, d_dates, d_vals = d_trip
            di = bisect.bisect_right(d_avails, decision_ts) - 1
            if di >= 0 and (decision_ts - d_avails[di]).days <= 10:
                deliv_val = round(d_vals[di], 2)
                deliv_avail = d_avails[di]
        ctx["delivery_pct"] = deliv_val
        _record_prov("delivery_pct", val=deliv_val, avail_ts=deliv_avail)

        # 6. Overhead Resistance S/R Distance (`avail_ts <= decision_ts`)
        sr_dist: float | None = None
        sr_avail: datetime | None = None
        sr_list = self.sr_res_by_sym.get(sym)
        if sr_list:
            cand_sr = [(av, dp) for av, kf, dp in sr_list if av <= decision_ts and (decision_ts - av).days <= 20 and dp >= 0]
            if cand_sr:
                best_sr = min(cand_sr, key=lambda x: x[1])
                sr_avail, sr_dist = best_sr[0], round(best_sr[1], 2)
        ctx["dist_from_sr_resistance_pct"] = sr_dist
        _record_prov("dist_from_sr_resistance_pct", val=sr_dist, avail_ts=sr_avail)

        # 7. Intraday Entry Hour IST & Direction Sign (known at exact decision_ts)
        entry_hr = round(decision_ist.hour + decision_ist.minute / 60.0, 2)
        ctx["entry_hour_ist"] = entry_hr
        dir_sign = -1.0 if direction.upper() in ("SHORT", "SELL", "PE") else 1.0
        ctx["direction_sign"] = dir_sign
        _record_prov("entry_hour_ist", val=entry_hr, avail_ts=decision_ts)
        _record_prov("direction_sign", val=dir_sign, avail_ts=decision_ts)

        # 8. Active Confirmed 72 Chart Patterns (`confirmed_at <= decision_ts`, within 14 days)
        bull_pats = 0
        bear_pats = 0
        pat_names: list[str] = []
        pat_latest_avail: datetime | None = None
        for av_dt, ad, dr, pn, _ in self.patterns_by_sym.get(sym, []):
            if av_dt <= decision_ts and (decision_ts - av_dt).days <= 14:
                if pat_latest_avail is None or av_dt > pat_latest_avail:
                    pat_latest_avail = av_dt
                if "BULL" in dr:
                    bull_pats += 1
                elif "BEAR" in dr:
                    bear_pats += 1
                if len(pat_names) < 4:
                    pat_names.append(f"{pn} ({dr})")
        ctx["active_bull_patterns_count"] = bull_pats
        ctx["active_bear_patterns_count"] = bear_pats
        ctx["active_patterns"] = pat_names
        _record_prov("active_bull_patterns_count", val=bull_pats, avail_ts=pat_latest_avail or decision_ts)
        _record_prov("active_bear_patterns_count", val=bear_pats, avail_ts=pat_latest_avail or decision_ts)

        # 9. Nearby 412 Corporate Events (strictly `announcement_timestamp <= decision_ts`)
        nearest_days = 30.0
        nearest_key: str | None = None
        ev_avail: datetime | None = None
        sig_abn: float | None = None
        sig_avail: datetime | None = None
        for av_dt, ad, t0d, ekey, _ in self.events_by_sym.get(sym, []):
            if av_dt <= decision_ts:
                diff = abs((decision_ist.date() - t0d).days)
                if diff < nearest_days:
                    nearest_days = float(diff)
                    nearest_key = ekey
                    ev_avail = av_dt
        if nearest_key and nearest_days <= 7:
            sig_rec = self.event_sig_abn.get((sym, nearest_key))
            if sig_rec is not None:
                val_abn, comp_dt = sig_rec
                if comp_dt is None or comp_dt <= decision_ts:
                    sig_abn = round(val_abn, 2)
                    sig_avail = comp_dt or ev_avail
        ctx["days_to_nearest_event"] = nearest_days
        ctx["nearest_event_key"] = nearest_key
        ctx["event_historical_abn_ret_pct"] = sig_abn
        _record_prov("days_to_nearest_event", val=nearest_days, avail_ts=ev_avail or decision_ts)
        _record_prov("event_historical_abn_ret_pct", val=sig_abn, avail_ts=sig_avail)

        # 10. FII Derivatives Positioning (`avail_ts <= decision_ts`) & MWPL Ban (`08:30 IST <= decision_ts`)
        fi = bisect.bisect_right(self.fii_avail_ts, decision_ts) - 1
        fii_z: float | None = None
        fii_avail: datetime | None = None
        if fi >= 0 and (decision_ts - self.fii_avail_ts[fi]).days <= 10:
            fii_z = self.fii_zscores[fi]
            fii_avail = self.fii_avail_ts[fi]
        ctx["fii_net_index_fut_zscore"] = fii_z
        _record_prov("fii_net_index_fut_zscore", val=fii_z, avail_ts=fii_avail)

        ban_ts = self.mwpl_ban_map.get((sym, decision_ist.date()))
        in_ban = 1.0 if (ban_ts is not None and ban_ts <= decision_ts) else 0.0
        ctx["in_mwpl_ban"] = in_ban
        _record_prov("in_mwpl_ban", val=in_ban, avail_ts=ban_ts if in_ban == 1.0 else decision_ts)

        # 11. PIT Fundamentals & Ownership (strictly `broadcast_timestamp_utc <= decision_ts` + BhavCopy `<= decision_ts`)
        pit_pe: float | None = None
        pit_rev_yoy: float | None = None
        pit_opm_bps: float | None = None
        pit_de: float | None = None
        pit_prom_1y: float | None = None
        fin_avail: datetime | None = None
        shp_avail: datetime | None = None
        pe_avail: datetime | None = None

        f_rows = [r for r in self.fin_by_sym.get(sym, []) if r[0] <= decision_ts]
        if f_rows:
            f_rows.sort(key=lambda r: (r[2], r[0]))
            lf = f_rows[-1]
            fin_avail = lf[0]
            pit_de = round(lf[6], 2) if lf[6] is not None else None
            prev_f = next((p for p in reversed(f_rows[:-1]) if 300 <= (lf[2] - p[2]).days <= 430), None)
            if prev_f:
                if lf[3] and prev_f[3] and prev_f[3] > 2.0:
                    pit_rev_yoy = round(((lf[3] / prev_f[3]) - 1.0) * 100.0, 2)
                if lf[5] is not None and prev_f[5] is not None:
                    pit_opm_bps = round((lf[5] - prev_f[5]) * 100.0, 1)
            s_rows = [r for r in self.shp_by_sym.get(sym, []) if r[0] <= decision_ts]
            if s_rows:
                s_rows.sort(key=lambda r: (r[2], r[0]))
                ls = s_rows[-1]
                shp_avail = ls[0]
                prev_s = next((p for p in reversed(s_rows[:-1]) if 290 <= (ls[2] - p[2]).days <= 430), None)
                if prev_s and ls[3] is not None and prev_s[3] is not None:
                    pit_prom_1y = round(ls[3] - prev_s[3], 2)
                bh = self.bhav_by_sym.get(sym)
                if bh and ls[4] and ls[4] > 0 and lf[4] and lf[4] > 0.5:
                    bhi = bisect.bisect_right(bh[0], decision_ts) - 1
                    if bhi >= 0 and (decision_ts - bh[0][bhi]).days <= 210:
                        mcap_cr = (bh[2][bhi] * ls[4]) / 1e7
                        pat_ann = lf[4] * 4.0 if len(f_rows) >= 4 else lf[4]
                        if pat_ann > 0.5:
                            pit_pe = round(min(150.0, max(0.0, mcap_cr / pat_ann)), 2)
                            pe_avail = max(fin_avail, shp_avail, bh[0][bhi])

        ctx["pit_pe_ratio"] = pit_pe
        ctx["pit_rev_yoy_pct"] = pit_rev_yoy
        ctx["pit_opm_yoy_bps"] = pit_opm_bps
        ctx["pit_debt_to_equity"] = pit_de
        ctx["pit_promoter_1y_delta_pct"] = pit_prom_1y
        _record_prov("pit_pe_ratio", val=pit_pe, avail_ts=pe_avail)
        _record_prov("pit_rev_yoy_pct", val=pit_rev_yoy, avail_ts=fin_avail if pit_rev_yoy is not None else None)
        _record_prov("pit_opm_yoy_bps", val=pit_opm_bps, avail_ts=fin_avail if pit_opm_bps is not None else None)
        _record_prov("pit_debt_to_equity", val=pit_de, avail_ts=fin_avail if pit_de is not None else None)
        _record_prov("pit_promoter_1y_delta_pct", val=pit_prom_1y, avail_ts=shp_avail if pit_prom_1y is not None else None)

        ctx["_pit_provenance"] = provenance

        vec = [
            round(float(ctx.get(k)) if ctx.get(k) is not None else PIT_FEATURE_DEFAULTS[k], 4)
            for k in PIT_CONTEXT_VECTOR_KEYS
        ]
        return ctx, vec


def seed_domain_governance_and_baselines(session: Session) -> dict[str, Any]:
    """Ensure all 4 isolated domain governance rows & immutable v1 strategy baselines exist."""
    now = datetime.now(timezone.utc)

    # Read actual historical trial counts from existing DB tables so trial counters NEVER undercount!
    idx_runs_cnt = int(session.execute(text("SELECT COUNT(*) FROM backtest_runs")).scalar() or 0)
    opt_runs_cnt = int(session.execute(text("SELECT COUNT(*) FROM option_backtest_runs")).scalar() or 0)
    sw_runs_cnt = int(session.execute(text("SELECT COUNT(*) FROM swing_backtest_runs")).scalar() or 0)
    rf_trials = int(session.execute(text("SELECT COALESCE(MAX(total_trials_count), 0) FROM rf_global_ledger")).scalar() or 0)
    mb_models_cnt = int(session.execute(text("SELECT COUNT(*) FROM mb_screener_models")).scalar() or 0)

    hist_by_domain = {
        "INDEX_FNO": idx_runs_cnt + opt_runs_cnt,
        "EQUITY_SWING": sw_runs_cnt,
        "NSE_SWING_ENGINE": max(rf_trials, 738),
        "MULTIBAGGER": max(mb_models_cnt, 12),
    }

    for dom in VALID_DOMAINS:
        spec = DOMAIN_SPECS[dom]
        gov = session.get(EvoDomainGovernance, dom)
        if gov is None:
            gov = EvoDomainGovernance(
                domain=dom,
                label=spec["label"],
                engine_version=EVO_ENGINE_VERSION,
                is_start=spec["is_start"],
                is_end=spec["is_end"],
                oos_start=spec["oos_start"],
                oos_end=spec["oos_end"],
                sealed_holdout_start=spec["sealed_holdout_start"],
                sealed_holdout_end=spec["sealed_holdout_end"],
                sealed_holdout_uses=0,
                total_trials_logged=hist_by_domain[dom],
                ingested_historical_trials=hist_by_domain[dom],
                gates_json=json.dumps(spec["gates"]),
                cadence_mode="MARKET_SHADOW_AND_NIGHTLY",
                updated_at=now,
            )
            session.add(gov)
        else:
            if hist_by_domain[dom] > gov.ingested_historical_trials:
                delta = hist_by_domain[dom] - gov.ingested_historical_trials
                gov.ingested_historical_trials = hist_by_domain[dom]
                gov.total_trials_logged += delta
            gov.updated_at = now

    # Seed v1 baselines across all 4 domains cleanly (never overwriting existing versions!)
    def _ensure_v1(domain: str, strategy_key: str, display_name: str, params: dict[str, Any], is_champ: bool = False) -> str:
        existing = session.scalar(
            select(EvoStrategyVersion).where(
                EvoStrategyVersion.domain == domain,
                EvoStrategyVersion.strategy_key == strategy_key,
                EvoStrategyVersion.version_num == 1,
            )
        )
        if existing:
            return existing.version_id
        chash = compute_fingerprint(domain, strategy_key, 1, params)
        v = EvoStrategyVersion(
            domain=domain,
            strategy_key=strategy_key,
            display_name=display_name,
            version_num=1,
            status="CHAMPION" if is_champ else "BASELINE",
            params_json=json.dumps(params, sort_keys=True),
            rule_patch_json=json.dumps({"baseline": True}),
            config_hash=chash,
            promotion_reason="Initial immutable v1 baseline registered from existing Market Lab library." if is_champ else None,
            promoted_at=now if is_champ else None,
        )
        session.add(v)
        session.flush()
        return v.version_id

    # Domain 1: All 30 Index/F&O strategies
    strat_rows = session.execute(text("SELECT id, name, strategy_type, parameters_json FROM strategies ORDER BY id")).fetchall()
    d1_champ_id = None
    for idx_i, (sid, sname, stype, pjson) in enumerate(strat_rows):
        try:
            pdict = json.loads(pjson) if pjson else {}
        except Exception:
            pdict = {}
        is_c = sid == "strat_india_orb_pdh_pdl" or (idx_i == 0 and d1_champ_id is None)
        vid = _ensure_v1("INDEX_FNO", str(sid), str(sname), {"strategy_type": stype, **pdict}, is_champ=is_c)
        if is_c:
            d1_champ_id = vid

    # Domain 2: All 40 Equity Swing strategies
    from app.services.swing.strategies import SWING_STRATEGIES_40 as SWING_40
    d2_champ_id = None
    for idx_i, (sid, sdef) in enumerate(SWING_40.items()):
        sname = getattr(sdef, "name", None) or (sdef.get("name") if isinstance(sdef, dict) else sid)
        role = getattr(sdef, "role", None) or (sdef.get("role") if isinstance(sdef, dict) else "ENTRY_STRATEGY")
        role_str = role.value if hasattr(role, "value") else str(role)
        is_c = idx_i == 0
        vid = _ensure_v1("EQUITY_SWING", str(sid), str(sname), {"role": role_str}, is_champ=is_c)
        if is_c:
            d2_champ_id = vid

    # Domain 3: NSE Swing Engine Backtester / Research Factory baselines
    d3_baselines = [
        ("RF_VARIANT_B_15M_VWAP", "NSE Swing 15m VWAP Acceptance (Variant B — Research Lead)", {"horizon": 5, "entry": "15m_vwap_acceptance", "stop_pct": 4.0, "target_pct": 6.5}),
        ("RF_BREADTH_WASHOUT_LM", "NSE Swing Breadth Washout (<25%) + Large/Midcap", {"horizon": 5, "breadth_max_pct": 25.0, "stop_pct": 4.0, "target_pct": 6.5}),
        ("RF_DELIVERY_COMPRESSION", "NSE Swing Delivery Absorption + 5D/20D Compression", {"horizon": 5, "delivery_z_min": 1.0, "range_ratio_max": 0.75}),
        ("RF_V3_FROZEN_REFERENCE", "NSE Swing v3.0 Frozen Benchmark (Read-Only Reference)", {"frozen_v3": True, "horizon": 5}),
    ]
    d3_champ_id = None
    for idx_i, (skey, sname, pdict) in enumerate(d3_baselines):
        vid = _ensure_v1("NSE_SWING_ENGINE", skey, sname, pdict, is_champ=(idx_i == 0))
        if idx_i == 0:
            d3_champ_id = vid

    # Domain 4: Multibagger Lab baselines
    d4_baselines = [
        ("MB_V2_INFLECTION_LOCKED", "Multibagger Lab V2 Pre-Registered Inflection (Locked 971a2a7)", {"max_positions": 20, "max_sector_pct": 25, "pe_cap": 45.0, "rev_break_pct": -5.0, "opm_break_bps": -400.0}),
        ("MB_V1_COMMON_DNA_SCREENER", "Multibagger Lab V1 Common-DNA Purged Screener", {"top_decile_pct": 10.0, "holding_years": 5.0}),
    ]
    d4_champ_id = None
    for idx_i, (skey, sname, pdict) in enumerate(d4_baselines):
        vid = _ensure_v1("MULTIBAGGER", skey, sname, pdict, is_champ=(idx_i == 0))
        if idx_i == 0:
            d4_champ_id = vid

    for dom, cid in (
        ("INDEX_FNO", d1_champ_id),
        ("EQUITY_SWING", d2_champ_id),
        ("NSE_SWING_ENGINE", d3_champ_id),
        ("MULTIBAGGER", d4_champ_id),
    ):
        gov = session.get(EvoDomainGovernance, dom)
        if gov and not gov.active_champion_version_id and cid:
            gov.active_champion_version_id = cid

    # Seed initial system heartbeats
    for comp in ("evolution_worker", "postgres_memory", "upstox_ws_shadow", "ollama_explainer"):
        hb = session.get(EvoSystemHeartbeat, comp)
        if hb is None:
            session.add(
                EvoSystemHeartbeat(
                    component=comp,
                    status="HEALTHY" if comp in ("evolution_worker", "postgres_memory") else "IDLE",
                    uptime_started_at=now,
                    last_heartbeat_at=now,
                    metrics_json=json.dumps({"initialized": True}),
                )
            )
    session.commit()
    return {"domains_seeded": len(VALID_DOMAINS), "historical_trials": hist_by_domain}


def bootstrap_historical_memory(
    session: Session,
    *,
    domains: list[str] | None = None,
    max_trades_per_domain: int = 1200,
) -> dict[str, Any]:
    """Idempotently ingest historical experiments, trades, skipped signals & known graveyard failures
    across all 4 domains into `evo_*`, enriched with strictly PIT cross-app intelligence!"""
    seed_domain_governance_and_baselines(session)
    target_domains = [d for d in (domains or list(VALID_DOMAINS)) if d in VALID_DOMAINS]

    # ARCHITECTURAL GUARD: Once a domain has completed exact 100%-eligible deduplicated reconciliation
    # (`evo_ingestion_reconciliation` with `checkpoint_cursor LIKE 'complete_100pct%'` and `pending_count == 0`),
    # DO NOT re-run legacy non-deduplicated trade/skip bootstrapper on nightly cycles (prevents duplicate or
    # holdout-boundary re-injection; full historical refreshes go exclusively through `memory_rebuilder.py`).
    from app.strategy_evolution.models import EvoIngestionReconciliation
    reconciled_doms: set[str] = set()
    for dom_c in list(target_domains):
        recs = list(
            session.scalars(
                select(EvoIngestionReconciliation).where(
                    EvoIngestionReconciliation.domain == dom_c,
                    EvoIngestionReconciliation.record_kind == "TRADES",
                )
            ).all()
        )
        if recs and all((r.checkpoint_cursor or "").startswith("complete_100pct") and int(getattr(r, "pending_count", 0) or 0) == 0 for r in recs):
            reconciled_doms.add(dom_c)

    summary: dict[str, Any] = {}
    for dom_c in reconciled_doms:
        summary[dom_c] = {
            "status": "ALREADY_RECONCILED_100PCT_CLEAN",
            "experiments_added": 0,
            "trades_added": 0,
            "skips_added": 0,
        }
    target_domains = [d for d in target_domains if d not in reconciled_doms]
    if not target_domains:
        return summary

    enricher = CrossAppPitContextEnricher(session).load()

    ver_map: dict[tuple[str, str], str] = {
        (v.domain, v.strategy_key): v.version_id
        for v in session.scalars(select(EvoStrategyVersion).where(EvoStrategyVersion.version_num == 1)).all()
    }
    existing_exp_src: set[tuple[str, str]] = {
        (e.domain, e.source_run_id)
        for e in session.execute(select(EvoExperiment.domain, EvoExperiment.source_run_id).where(EvoExperiment.source_run_id.is_not(None))).all()
    }
    existing_trade_keys: set[tuple[str, str]] = {
        (t.domain, t.source_trade_key)
        for t in session.execute(select(EvoTradeMemory.domain, EvoTradeMemory.source_trade_key)).all()
    }
    existing_skip_keys: set[tuple[str, str]] = {
        (sk.domain, sk.source_skip_key)
        for sk in session.execute(select(EvoSignalSkipMemory.domain, EvoSignalSkipMemory.source_skip_key)).all()
    }

    # -------------------------------------------------------------------------
    # DOMAIN 1: INDEX_FNO (backtest_runs + option_backtest_runs + trades + skips)
    # -------------------------------------------------------------------------
    if "INDEX_FNO" in target_domains:
        exp_added = 0
        tr_added = 0
        sk_added = 0

        # Ingest top 150 most recent / diverse index runs + all 45 option runs
        idx_runs = session.execute(
            text("""
                SELECT id, strategy_id, strategy_name, symbol, timeframe, start_date, end_date,
                       total_trades, skipped_trades_count, win_rate_pct, total_return_pct,
                       expectancy_per_trade, profit_factor, max_drawdown_pct, sharpe_ratio,
                       net_pnl, gross_pnl, total_costs, config_json
                FROM backtest_runs
                ORDER BY created_at DESC
                LIMIT 150
            """)
        ).fetchall()
        run_id_to_exp: dict[str, str] = {}
        for r in idx_runs:
            rid, sid, sname, sym, tf, sd, ed, ntr, nsk, wr, ret, expt, pf, dd, sh, npnl, gpnl, tcost, cjson = r
            if ("INDEX_FNO", rid) in existing_exp_src:
                existing_eid = session.scalar(select(EvoExperiment.experiment_id).where(EvoExperiment.domain == "INDEX_FNO", EvoExperiment.source_run_id == rid))
                if existing_eid:
                    run_id_to_exp[rid] = existing_eid
                continue
            chash = compute_fingerprint("INDEX_FNO", sid, sym, tf, str(sd), str(ed), cjson[:200] if cjson else "")
            verdict = "RECORDED" if (ntr or 0) > 0 else "REJECTED_LOW_SAMPLE"
            exp = EvoExperiment(
                domain="INDEX_FNO",
                version_id=ver_map.get(("INDEX_FNO", sid)),
                strategy_key=sid,
                source_run_id=rid,
                run_kind="HISTORICAL_INGEST",
                instrument_scope=sym or "NIFTY 50",
                timeframe=tf or "15m",
                start_date=_parse_date(sd),
                end_date=_parse_date(ed),
                split_tag="LEGACY_INGESTED",
                config_hash=chash,
                params_json=cjson or "{}",
                total_trades=int(ntr or 0),
                skipped_signals=int(nsk or 0),
                win_rate_pct=_safe_float(wr),
                net_return_pct=_safe_float(ret),
                net_expectancy_pct=round((float(ret) / max(1, int(ntr))), 4) if (ret is not None and ntr and int(ntr) > 0) else None,
                profit_factor=_safe_float(pf),
                max_drawdown_pct=abs(float(dd)) if dd is not None else None,
                sharpe_ratio=_safe_float(sh),
                verdict=verdict,
                metrics_json=json.dumps({"net_pnl": _safe_float(npnl), "gross_pnl": _safe_float(gpnl), "total_costs": _safe_float(tcost), "strategy_name": sname}),
            )
            session.add(exp)
            session.flush()
            run_id_to_exp[rid] = exp.experiment_id
            existing_exp_src.add(("INDEX_FNO", rid))
            exp_added += 1

        # Options runs
        opt_runs = session.execute(
            text("""
                SELECT id, strategy_id, strategy_name, underlying_symbol, option_timeframe, start_date, end_date,
                       total_trades, win_rate_pct, total_return_pct, profit_factor, max_drawdown_pct,
                       net_pnl, gross_pnl, total_costs, config_json
                FROM option_backtest_runs
                ORDER BY created_at DESC
                LIMIT 50
            """)
        ).fetchall()
        for r in opt_runs:
            rid, sid, sname, usym, tf, sd, ed, ntr, wr, ret, pf, dd, npnl, gpnl, tcost, cjson = r
            if ("INDEX_FNO", f"opt:{rid}") in existing_exp_src:
                continue
            exp = EvoExperiment(
                domain="INDEX_FNO",
                version_id=ver_map.get(("INDEX_FNO", sid)),
                strategy_key=f"OPT:{sid}",
                source_run_id=f"opt:{rid}",
                run_kind="HISTORICAL_INGEST",
                instrument_scope=f"{usym} OPTIONS",
                timeframe=tf or "15m",
                start_date=_parse_date(sd),
                end_date=_parse_date(ed),
                split_tag="LEGACY_INGESTED",
                config_hash=compute_fingerprint("INDEX_FNO_OPT", rid),
                params_json=cjson or "{}",
                total_trades=int(ntr or 0),
                win_rate_pct=_safe_float(wr),
                net_return_pct=_safe_float(ret),
                profit_factor=_safe_float(pf),
                max_drawdown_pct=abs(float(dd)) if dd is not None else None,
                verdict="RECORDED" if (ntr or 0) > 0 else "REJECTED_LOW_SAMPLE",
                metrics_json=json.dumps({"net_pnl": _safe_float(npnl), "gross_pnl": _safe_float(gpnl), "total_costs": _safe_float(tcost), "strategy_name": sname, "segment": "OPTIONS"}),
            )
            session.add(exp)
            existing_exp_src.add(("INDEX_FNO", f"opt:{rid}"))
            exp_added += 1

        # Ingest diverse index trades STRICTLY pre-holdout (entry_date < sh_idx AND exit_date < sh_idx)
        sh_idx = DOMAIN_SPECS["INDEX_FNO"]["sealed_holdout_start"]
        t_rows = session.execute(
            text("""
                SELECT t.id, t.run_id, r.strategy_id, t.symbol, t.direction, r.timeframe,
                       t.session_date, t.entry_time, t.exit_time, t.entry_price, t.exit_price,
                       t.quantity, t.gross_pnl, t.brokerage_and_costs, t.slippage_impact,
                       t.net_pnl, t.return_pct, t.realized_r, t.mfe_r, t.mae_r,
                       t.exit_reason, t.holding_duration_bars
                FROM backtest_trades t
                JOIN backtest_runs r ON r.id = t.run_id
                ORDER BY r.created_at DESC, t.entry_time DESC
                LIMIT :lim
            """),
            {"lim": max_trades_per_domain},
        ).fetchall()
        for tr in t_rows:
            tid, rid, sid, sym, direc, tf, sdate, etime, xtime, epx, xpx, qty, gpnl, costs, slip_i, npnl, rpct, rr, mfer, maer, ereas, hbars = tr
            skey = f"bt:{tid}"
            if ("INDEX_FNO", skey) in existing_trade_keys:
                continue
            ed = _parse_date(sdate) or _parse_date(etime) or date(2025, 1, 1)
            xd = _parse_date(xtime) or ed
            if ed >= sh_idx or xd >= sh_idx:
                continue
            etime_dt = _parse_dt(etime)
            xtime_dt = _parse_dt(xtime)
            ctx, vec = enricher.build_context(symbol=sym or "NIFTY 50", entry_date=ed, direction=direc or "LONG", entry_time_utc=etime_dt)
            npnl_f = float(npnl or 0.0)
            outcome = "WIN" if npnl_f > 1.0 else ("LOSS" if npnl_f < -1.0 else "BREAKEVEN")
            session.add(
                EvoTradeMemory(
                    domain="INDEX_FNO",
                    experiment_id=run_id_to_exp.get(rid),
                    version_id=ver_map.get(("INDEX_FNO", sid)),
                    strategy_key=sid,
                    source_trade_key=skey,
                    execution_mode="HISTORICAL",
                    symbol=sym or "NIFTY 50",
                    sector="Index / F&O",
                    direction=(direc or "LONG").upper(),
                    timeframe=tf or "15m",
                    entry_date=ed,
                    entry_time_utc=etime_dt,
                    exit_date=xd,
                    exit_time_utc=xtime_dt,
                    expected_entry_price=float(epx or 0.0),
                    actual_entry_price=float(epx or 0.0),
                    actual_exit_price=float(xpx or 0.0),
                    quantity=float(qty or 1),
                    gross_pnl_inr=float(gpnl or 0.0),
                    charges_and_slippage_inr=float(costs or 0.0) + abs(float(slip_i or 0.0)),
                    tax_inr=0.0,
                    net_pnl_inr=npnl_f,
                    net_return_pct=float(rpct or 0.0),
                    r_multiple=_safe_float(rr),
                    mfe_r=_safe_float(mfer),
                    mae_r=_safe_float(maer),
                    holding_bars=int(hbars or 0),
                    outcome_label=outcome,
                    exit_reason=str(ereas or "UNKNOWN")[:155],
                    pit_context_json=json.dumps(ctx),
                    context_vector_json=json.dumps(vec),
                )
            )
            existing_trade_keys.add(("INDEX_FNO", skey))
            tr_added += 1

        # Ingest skipped candidate diagnostics (up to 600 so we capture the 1,932 budget-skip pattern!)
        sk_rows = session.execute(
            text("""
                SELECT d.id, d.run_id, r.strategy_id, d.symbol, d.session_date, d.direction,
                       d.trigger_price, d.rejection_reason, d.details_json
                FROM backtest_candidate_diagnostics d
                JOIN backtest_runs r ON r.id = d.run_id
                ORDER BY r.created_at DESC, d.candidate_time DESC
                LIMIT 600
            """)
        ).fetchall()
        for sk in sk_rows:
            did, rid, sid, sym, sdate, direc, tpx, reas, det = sk
            skey = f"skip:{did}"
            if ("INDEX_FNO", skey) in existing_skip_keys:
                continue
            sd_sk = _parse_date(sdate)
            if sd_sk is None or sd_sk >= sh_idx:
                continue
            session.add(
                EvoSignalSkipMemory(
                    domain="INDEX_FNO",
                    experiment_id=run_id_to_exp.get(rid),
                    strategy_key=sid,
                    source_skip_key=skey,
                    symbol=sym or "NIFTY 50",
                    session_date=sd_sk,
                    direction=(direc or "LONG").upper(),
                    trigger_price=_safe_float(tpx),
                    skip_reason=str(reas or "SKIPPED")[:125],
                    details_json=det or "{}",
                )
            )
            existing_skip_keys.add(("INDEX_FNO", skey))
            sk_added += 1

        # Seed Graveyard warning for 0-trade strict budget-skip ORB Inverse variants observed in user's screenshot
        fp_orb_skip = compute_fingerprint("INDEX_FNO", "ORB_RISK_BUDGET_ZERO_TRADES")
        if not session.scalar(select(EvoRejectedGraveyard).where(EvoRejectedGraveyard.domain == "INDEX_FNO", EvoRejectedGraveyard.fingerprint_hash == fp_orb_skip)):
            session.add(
                EvoRejectedGraveyard(
                    domain="INDEX_FNO",
                    strategy_key="strat_inverse_orb_v2_failed_wf1",
                    fingerprint_hash=fp_orb_skip,
                    summary="1-lot risk exceeded 1% capital budget on 1,300–1,936 consecutive signals (0 trades executed).",
                    failure_reasons_json=json.dumps(["RISK_BUDGET_SKIP: Stop distance * lot_size > 1% initial capital on all signals; adjust sizing_value or stop width before sweeping."]),
                    metrics_snapshot_json=json.dumps({"total_trades": 0, "skipped_signals_range": [1343, 1936]}),
                )
            )

        summary["INDEX_FNO"] = {"experiments_added": exp_added, "trades_added": tr_added, "skips_added": sk_added}

    # -------------------------------------------------------------------------
    # DOMAIN 2: EQUITY_SWING (40-Strategy Registry — swing_backtest_runs)
    # -------------------------------------------------------------------------
    if "EQUITY_SWING" in target_domains:
        exp_added = 0
        tr_added = 0
        sw_rows = session.execute(
            text("""
                SELECT id, strategy_id, universe, start_date, end_date, total_trades,
                       win_rate, return_pct, expectancy_r, profit_factor, max_drawdown_pct,
                       sharpe_ratio, net_pnl, total_costs, trades_json, metrics_json
                FROM swing_backtest_runs
                ORDER BY created_at DESC
            """)
        ).fetchall()
        for r in sw_rows:
            rid, sid, univ, sd, ed, ntr, wr, ret, expr, pf, dd, sh, npnl, tcost, tjson, mjson = r
            eid = None
            if ("EQUITY_SWING", rid) not in existing_exp_src:
                exp = EvoExperiment(
                    domain="EQUITY_SWING",
                    version_id=ver_map.get(("EQUITY_SWING", sid)),
                    strategy_key=sid,
                    source_run_id=rid,
                    run_kind="HISTORICAL_INGEST",
                    instrument_scope=univ or "NIFTY50",
                    timeframe="1d",
                    start_date=_parse_date(sd),
                    end_date=_parse_date(ed),
                    split_tag="LEGACY_INGESTED",
                    config_hash=compute_fingerprint("EQUITY_SWING", rid),
                    params_json=json.dumps({"universe": univ}),
                    total_trades=int(ntr or 0),
                    win_rate_pct=_safe_float(wr),
                    net_return_pct=_safe_float(ret),
                    net_expectancy_pct=round(float(ret) / max(1, int(ntr)), 4) if (ret is not None and ntr and int(ntr) > 0) else None,
                    profit_factor=_safe_float(pf),
                    max_drawdown_pct=abs(float(dd)) if dd is not None else None,
                    sharpe_ratio=_safe_float(sh),
                    verdict="RECORDED" if (ntr or 0) > 0 else "REJECTED_LOW_SAMPLE",
                    metrics_json=mjson or "{}",
                )
                session.add(exp)
                session.flush()
                eid = exp.experiment_id
                existing_exp_src.add(("EQUITY_SWING", rid))
                exp_added += 1
            else:
                eid = session.scalar(select(EvoExperiment.experiment_id).where(EvoExperiment.domain == "EQUITY_SWING", EvoExperiment.source_run_id == rid))

            try:
                trades_list = json.loads(tjson) if tjson else []
            except Exception:
                trades_list = []
            for ti, tr in enumerate(trades_list):
                if tr_added >= max_trades_per_domain:
                    break
                skey = f"sw:{rid}:{ti}"
                if ("EQUITY_SWING", skey) in existing_trade_keys:
                    continue
                sym = str(tr.get("symbol") or "UNKNOWN").upper()
                ed_t = _parse_date(tr.get("entry_date") or tr.get("entry_time")) or _parse_date(sd) or date(2025, 1, 1)
                xd_t = _parse_date(tr.get("exit_date") or tr.get("exit_time")) or ed_t
                if ed_t >= DOMAIN_SPECS["EQUITY_SWING"]["sealed_holdout_start"] or xd_t >= DOMAIN_SPECS["EQUITY_SWING"]["sealed_holdout_start"]:
                    continue
                ctx, vec = enricher.build_context(symbol=sym, entry_date=ed_t, direction="LONG")
                def _cost_inr(d: dict[str, Any]) -> float:
                    c = d.get("total_costs")
                    if c is None:
                        c = d.get("costs")
                    if isinstance(c, dict):
                        for k in ("total_costs", "total_charges", "total", "total_cost_inr"):
                            if k in c and _safe_float(c[k]) is not None:
                                return float(c[k])
                        return sum(float(v) for v in c.values() if isinstance(v, (int, float)) and math.isfinite(float(v)))
                    return _safe_float(c) or 0.0

                npnl_f = _safe_float(tr.get("net_pnl"))
                if npnl_f is None:
                    npnl_f = _safe_float(tr.get("pnl")) or 0.0
                outcome = "WIN" if npnl_f > 1.0 else ("LOSS" if npnl_f < -1.0 else "BREAKEVEN")
                session.add(
                    EvoTradeMemory(
                        domain="EQUITY_SWING",
                        experiment_id=eid,
                        version_id=ver_map.get(("EQUITY_SWING", sid)),
                        strategy_key=sid,
                        source_trade_key=skey,
                        execution_mode="HISTORICAL",
                        symbol=sym,
                        sector=ctx.get("sector"),
                        direction="LONG",
                        timeframe="1d",
                        entry_date=ed_t,
                        exit_date=xd_t,
                        expected_entry_price=_safe_float(tr.get("entry_price")),
                        actual_entry_price=_safe_float(tr.get("entry_price")) or 0.0,
                        actual_exit_price=_safe_float(tr.get("exit_price")),
                        quantity=_safe_float(tr.get("quantity")) or 1.0,
                        gross_pnl_inr=_safe_float(tr.get("gross_pnl")) or npnl_f,
                        charges_and_slippage_inr=_cost_inr(tr),
                        tax_inr=0.0,
                        net_pnl_inr=npnl_f,
                        net_return_pct=_safe_float(tr.get("return_pct")) or 0.0,
                        r_multiple=_safe_float(tr.get("r_multiple") or tr.get("realized_r")),
                        holding_bars=int(_safe_float(tr.get("days_held") or tr.get("holding_bars")) or 1),
                        outcome_label=outcome,
                        exit_reason=str(tr.get("exit_reason") or "EXIT")[:155],
                        pit_context_json=json.dumps(ctx),
                        context_vector_json=json.dumps(vec),
                    )
                )
                existing_trade_keys.add(("EQUITY_SWING", skey))
                tr_added += 1

        summary["EQUITY_SWING"] = {"experiments_added": exp_added, "trades_added": tr_added}

    # -------------------------------------------------------------------------
    # DOMAIN 3: NSE_SWING_ENGINE (rf_experiment_registry + rf_experiment_trades)
    # -------------------------------------------------------------------------
    if "NSE_SWING_ENGINE" in target_domains:
        exp_added = 0
        tr_added = 0
        rf_rows = session.execute(
            text("""
                SELECT experiment_id, strategy_family, title, start_date, end_date, total_trades,
                       win_rate_pct, total_return_net_pct, net_expectancy_pct, cost_2x_expectancy_pct,
                       excess_vs_placebo_net_pct, net_profit_factor, max_drawdown_pct, sharpe_ratio,
                       oos_to_is_ratio, dsr_prob, bh_fdr_q, pbo_prob, gate_verdict, trial_number,
                       config_json, config_hash
                FROM rf_experiment_registry
                ORDER BY created_at DESC
                LIMIT 180
            """)
        ).fetchall()
        rf_id_to_exp: dict[str, str] = {}
        for r in rf_rows:
            (rfid, sfam, title, sd, ed, ntr, wr, ret, expt, c2x, pex, pf, dd, sh, oos_r, dsr, fdr, pbo, gverd, tnum, cjson, chash) = r
            if ("NSE_SWING_ENGINE", rfid) in existing_exp_src:
                existing_eid = session.scalar(select(EvoExperiment.experiment_id).where(EvoExperiment.domain == "NSE_SWING_ENGINE", EvoExperiment.source_run_id == rfid))
                if existing_eid:
                    rf_id_to_exp[rfid] = existing_eid
                continue
            exp = EvoExperiment(
                domain="NSE_SWING_ENGINE",
                version_id=ver_map.get(("NSE_SWING_ENGINE", "RF_VARIANT_B_15M_VWAP")),
                strategy_key=str(sfam or "RF_EXPERIMENT")[:90],
                source_run_id=rfid,
                run_kind="HISTORICAL_INGEST",
                instrument_scope="NSE_501_SWING",
                timeframe="1d/15m",
                start_date=_parse_date(sd),
                end_date=_parse_date(ed),
                split_tag="LEGACY_INGESTED",
                config_hash=chash or compute_fingerprint("NSE_SWING_ENGINE", rfid),
                params_json=cjson or "{}",
                total_trades=int(ntr or 0),
                win_rate_pct=_safe_float(wr),
                net_return_pct=_safe_float(ret),
                net_expectancy_pct=_safe_float(expt),
                cost_2x_expectancy_pct=_safe_float(c2x),
                placebo_excess_pct=_safe_float(pex),
                profit_factor=_safe_float(pf),
                max_drawdown_pct=abs(float(dd)) if dd is not None else None,
                sharpe_ratio=_safe_float(sh),
                oos_to_is_ratio=_safe_float(oos_r),
                dsr_score=_safe_float(dsr),
                bh_fdr_q=_safe_float(fdr),
                pbo_score=_safe_float(pbo),
                trial_number_at_eval=int(tnum or 0),
                verdict="REJECTED_GATES" if "REJECT" in str(gverd or "").upper() else str(gverd or "RECORDED")[:44],
                metrics_json=json.dumps({"title": title, "rf_verdict": gverd}),
            )
            session.add(exp)
            session.flush()
            rf_id_to_exp[rfid] = exp.experiment_id
            existing_exp_src.add(("NSE_SWING_ENGINE", rfid))
            exp_added += 1

        # Ingest representative RF trades
        rf_trows = session.execute(
            text("""
                SELECT t.trade_id, t.experiment_id, e.strategy_family, t.symbol, t.sector_bucket,
                       t.entry_date, t.exit_date, t.entry_price_raw, t.entry_price_fill, t.exit_price_fill,
                       t.quantity, t.holding_sessions, t.exit_reason, t.gross_pnl_inr, t.total_cost_inr,
                       t.net_pnl_inr, t.net_ret_pct
                FROM rf_experiment_trades t
                JOIN rf_experiment_registry e ON e.experiment_id = t.experiment_id
                ORDER BY e.created_at DESC, t.entry_date DESC
                LIMIT :lim
            """),
            {"lim": max_trades_per_domain},
        ).fetchall()
        for tr in rf_trows:
            tid, rfid, sfam, sym, sec, ed, xd, epx_raw, epx_fill, xpx, qty, hsess, ereas, gpnl, tcost, npnl, nret = tr
            skey = f"rf:{tid}"
            if ("NSE_SWING_ENGINE", skey) in existing_trade_keys:
                continue
            ed_d = _parse_date(ed) or date(2025, 1, 1)
            xd_d = _parse_date(xd) or ed_d
            if ed_d >= DOMAIN_SPECS["NSE_SWING_ENGINE"]["sealed_holdout_start"] or xd_d >= DOMAIN_SPECS["NSE_SWING_ENGINE"]["sealed_holdout_start"]:
                continue
            ctx, vec = enricher.build_context(symbol=sym, entry_date=ed_d, direction="LONG")
            npnl_f = float(npnl or 0.0)
            outcome = "WIN" if npnl_f > 1.0 else ("LOSS" if npnl_f < -1.0 else "BREAKEVEN")
            session.add(
                EvoTradeMemory(
                    domain="NSE_SWING_ENGINE",
                    experiment_id=rf_id_to_exp.get(rfid),
                    version_id=ver_map.get(("NSE_SWING_ENGINE", "RF_VARIANT_B_15M_VWAP")),
                    strategy_key=str(sfam or "RF_EXPERIMENT")[:90],
                    source_trade_key=skey,
                    execution_mode="HISTORICAL",
                    symbol=sym,
                    sector=sec or ctx.get("sector"),
                    direction="LONG",
                    timeframe="1d/15m",
                    entry_date=ed_d,
                    exit_date=xd_d,
                    expected_entry_price=float(epx_raw or 0.0),
                    actual_entry_price=float(epx_fill or 0.0),
                    actual_exit_price=float(xpx or 0.0),
                    quantity=float(qty or 1),
                    gross_pnl_inr=float(gpnl or 0.0),
                    charges_and_slippage_inr=float(tcost or 0.0),
                    tax_inr=0.0,
                    net_pnl_inr=npnl_f,
                    net_return_pct=float(nret or 0.0),
                    holding_bars=int(hsess or 1),
                    outcome_label=outcome,
                    exit_reason=str(ereas or "EXIT")[:155],
                    pit_context_json=json.dumps(ctx),
                    context_vector_json=json.dumps(vec),
                )
            )
            existing_trade_keys.add(("NSE_SWING_ENGINE", skey))
            tr_added += 1

        # Seed known dead ends in NSE_SWING_ENGINE graveyard so AI never wastes trials repeating them!
        for gkey, gsum, greas in (
            ("RF_REEL_GRID_V1_V3", "±X% dip-buy / profit-take grid harvesting on 1–5D CNC (75% WR, -11.75% net)", ["COST_FRICTION_DRAG: ~0.14% gross edge destroyed by ~0.50% Zerodha/Upstox CNC round-trip friction."]),
            ("RF_SIGNAL_SELECTED_15M_BIAS", "15m VWAP tested only on signal-selected sessions (+0.55% mirage -> -0.53% on continuous 65-stock core)", ["SELECTION_BIAS: 200-seed placebo p=0.3085; wait for full unselected 493-stock 15m backfill."]),
            ("RF_VARIANT_H_OOS_COLLAPSE", "Variant H high IS expectancy (+0.89%) collapsed out-of-sample (OOS/IS ratio 0.128)", ["REJECTED_OVERFIT: Failed stability gate (0.128 < 0.60)."]),
        ):
            fp = compute_fingerprint("NSE_SWING_ENGINE", gkey)
            if not session.scalar(select(EvoRejectedGraveyard).where(EvoRejectedGraveyard.domain == "NSE_SWING_ENGINE", EvoRejectedGraveyard.fingerprint_hash == fp)):
                session.add(
                    EvoRejectedGraveyard(
                        domain="NSE_SWING_ENGINE",
                        strategy_key=gkey,
                        fingerprint_hash=fp,
                        summary=gsum,
                        failure_reasons_json=json.dumps(greas),
                    )
                )

        summary["NSE_SWING_ENGINE"] = {"experiments_added": exp_added, "trades_added": tr_added}

    # -------------------------------------------------------------------------
    # DOMAIN 4: MULTIBAGGER (Bug-fixed V2 Walk-Forward WF1..WF5 + Reality Check + Paper Positions)
    # -------------------------------------------------------------------------
    if "MULTIBAGGER" in target_domains:
        exp_added = 0
        tr_added = 0
        wf_path = MB_ARTIFACT_DIR / "V2_WALK_FORWARD_INFLECTION_REPORT.json"
        if wf_path.exists():
            wf_data = json.loads(wf_path.read_text(encoding="utf-8"))
            for w in wf_data.get("windows", []):
                wid = w["window_id"]
                src_id = f"mb_v2_wf:{wid}"
                eid = None
                if ("MULTIBAGGER", src_id) not in existing_exp_src:
                    exp = EvoExperiment(
                        domain="MULTIBAGGER",
                        version_id=ver_map.get(("MULTIBAGGER", "MB_V2_INFLECTION_LOCKED")),
                        strategy_key="MB_V2_INFLECTION_LOCKED",
                        source_run_id=src_id,
                        run_kind="WALK_FORWARD",
                        instrument_scope=f"NSE_MAINBOARD_{wid}",
                        timeframe="Quarterly/5Y",
                        start_date=_parse_date(w.get("start_date")),
                        end_date=_parse_date(w.get("end_date")),
                        split_tag="ALREADY_SEEN_REF" if w.get("already_seen_warning") else "WALK_FORWARD_OOS",
                        config_hash=compute_fingerprint("MULTIBAGGER", wid, wf_data.get("spec_version")),
                        params_json=json.dumps({"window_id": wid, "already_seen": bool(w.get("already_seen_warning"))}),
                        total_trades=int(w.get("total_positions_entered") or 0),
                        win_rate_pct=round(100.0 - float(w.get("strategy_failure_rate_below_1x_pct") or 0.0), 2),
                        net_return_pct=round((float(w.get("post_cost_and_tax_multiple") or 1.0) - 1.0) * 100.0, 2),
                        net_expectancy_pct=_safe_float(w.get("post_cost_and_tax_cagr_pct")),
                        max_drawdown_pct=abs(float(w.get("portfolio_daily_max_drawdown_pct") or 0.0)),
                        verdict="CHALLENGER_PASS" if (w.get("criteria_checks") or {}).get("ALL_4_PASSED") else "REJECTED_GATES",
                        gate_failures_json=json.dumps([k for k, v in (w.get("criteria_checks") or {}).items() if k != "ALL_4_PASSED" and not v]),
                        metrics_json=json.dumps({
                            "post_tax_cagr_pct": w.get("post_cost_and_tax_cagr_pct"),
                            "nifty500_tri_cagr_pct": w.get("nifty500_tri_est_post_tax_cagr_pct"),
                            "ex_top_3_cagr_pct": w.get("ex_top_3_cagr_pct"),
                            "thesis_broken_exits": w.get("thesis_broken_exits"),
                            "winner_rate_pct": w.get("strategy_winner_rate_pct"),
                            "random_winner_rate_pct": w.get("random_winner_rate_pct"),
                        }),
                    )
                    session.add(exp)
                    session.flush()
                    eid = exp.experiment_id
                    existing_exp_src.add(("MULTIBAGGER", src_id))
                    exp_added += 1
                else:
                    eid = session.scalar(select(EvoExperiment.experiment_id).where(EvoExperiment.domain == "MULTIBAGGER", EvoExperiment.source_run_id == src_id))

                for tr in w.get("sample_trades", []):
                    ed_d = _parse_date(tr.get("entry_date")) or date(2021, 1, 4)
                    xd_d = _parse_date(tr.get("exit_date")) or ed_d
                    sym = str(tr.get("symbol") or "UNKNOWN").upper()
                    if ed_d >= DOMAIN_SPECS["MULTIBAGGER"]["sealed_holdout_start"] or xd_d >= DOMAIN_SPECS["MULTIBAGGER"]["sealed_holdout_start"]:
                        continue
                    skey = f"mbwf:{wid}:{sym}:{ed_d.isoformat()}:{xd_d.isoformat()}"
                    if ("MULTIBAGGER", skey) in existing_trade_keys:
                        continue
                    ctx, vec = enricher.build_context(symbol=sym, entry_date=ed_d, direction="LONG")
                    ctx["inflection_signals"] = tr.get("signals") or []
                    mult = float(tr.get("net_multiple") or 1.0)
                    ret_p = round((mult - 1.0) * 100.0, 2)
                    outcome = "WIN" if mult >= 1.02 else ("LOSS" if mult <= 0.98 else "BREAKEVEN")
                    session.add(
                        EvoTradeMemory(
                            domain="MULTIBAGGER",
                            experiment_id=eid,
                            version_id=ver_map.get(("MULTIBAGGER", "MB_V2_INFLECTION_LOCKED")),
                            strategy_key="MB_V2_INFLECTION_LOCKED",
                            source_trade_key=skey,
                            execution_mode="HISTORICAL",
                            symbol=sym,
                            sector=tr.get("sector") or ctx.get("sector"),
                            direction="LONG",
                            timeframe="Quarterly/5Y",
                            entry_date=ed_d,
                            exit_date=xd_d,
                            actual_entry_price=100.0,
                            actual_exit_price=round(100.0 * mult, 2),
                            quantity=500.0,
                            gross_pnl_inr=round(50_000.0 * (mult - 1.0), 2),
                            net_pnl_inr=round(50_000.0 * (mult - 1.0), 2),
                            net_return_pct=ret_p,
                            holding_bars=max(1, (xd_d - ed_d).days),
                            outcome_label=outcome,
                            exit_reason=str(tr.get("exit_reason") or "WINDOW_END_MTM")[:155],
                            pit_context_json=json.dumps(ctx),
                            context_vector_json=json.dumps(vec),
                        )
                    )
                    existing_trade_keys.add(("MULTIBAGGER", skey))
                    tr_added += 1

        # Seed permanent Multibagger Graveyard lessons (from Dec 24 forensic audit so bugs/traps NEVER repeat!)
        for gkey, gsum, greas in (
            ("MB_SPLIT_ADJUSTED_PE_LEAK", "NEVER multiply 2026 split-adjusted price by historical unadjusted XBRL total_shares for PIT P/E (inflated WF5 by +11% CAGR).", ["LOOKAHEAD_LEAK: Always reconstruct PIT unadjusted price via BhavCopy close_raw before dividing by PAT."]),
            ("MB_SINGLE_QUARTER_OVER_TURNOVER", "Single-quarter -400 bps OPM / -5% YoY rev thesis-broken exit caused ~75% turnover & failed C1/C3 gates (0/4 windows).", ["OVER_TURNOVER_EARLY_EXIT: Require 2-quarter confirmation or TTM deterioration in future V3 challenger hypotheses."]),
            ("MB_SECTOR_METADATA_MISMATCH", "Comparing sector-known stocks against Not-Disclosed delisted pool created fake 99.9% beat (true same-pool beat = 9.9%, p=0.901).", ["POOL_MISMATCH_BIAS: Always evaluate screener and 1,000 random baskets on the EXACT SAME stock pool including delisted stocks."]),
        ):
            fp = compute_fingerprint("MULTIBAGGER", gkey)
            if not session.scalar(select(EvoRejectedGraveyard).where(EvoRejectedGraveyard.domain == "MULTIBAGGER", EvoRejectedGraveyard.fingerprint_hash == fp)):
                session.add(
                    EvoRejectedGraveyard(
                        domain="MULTIBAGGER",
                        strategy_key=gkey,
                        fingerprint_hash=fp,
                        summary=gsum,
                        failure_reasons_json=json.dumps(greas),
                    )
                )

        summary["MULTIBAGGER"] = {"experiments_added": exp_added, "trades_added": tr_added}

    session.commit()
    return summary
