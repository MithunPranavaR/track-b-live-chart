"""Hard Eligibility Gates, Bullish Setup Screening, Fixed 100-Point Scoring & Rejection Explanation Engine.

Core Product Principle:
  "THE ENGINE MUST BE ABLE TO SAY NO."
  A stock with a score of 92/100 MUST still be rejected/blocked when a hard eligibility gate,
  market RISK_OFF block, event blackout, breakout filter, stop geometry, or <1.5R realistic
  reward fails. No numeric score ever manufactures a trade.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from app.services.nse_swing.calendar_service import default_calendar
from app.services.nse_swing.config_loader import LoadedSwingConfig


@dataclass(frozen=True)
class RuleEvaluation:
    rule_id: str
    category: str
    severity: str  # PASS | WARNING | REJECT | BLOCK | DATA_INCOMPLETE
    passed: bool
    observed_value: Any
    threshold: Any
    unit: str
    as_of: str
    message: str
    source_refs: list[str]
    reconsider_when: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _severity_sort_key(r: RuleEvaluation) -> int:
    # Ordered: hard eligibility -> market risk -> setup failures -> execution/risk failures -> data warnings -> pass
    if r.passed:
        return 99
    if r.rule_id.startswith("ELIG-"):
        return 1
    if r.rule_id.startswith("MKT-"):
        return 2
    if r.rule_id.startswith("DATA-"):
        return 3
    if r.rule_id.startswith("SETUP-"):
        return 4
    if r.rule_id.startswith("RISK-"):
        return 5
    return 10


def _score_band(score: float, bands: dict[str, int]) -> str:
    if score >= bands.get("strong_candidate_min", 85):
        return "Strong candidate"
    if score >= bands.get("good_candidate_min", 75):
        return "Good candidate"
    if score >= bands.get("watchlist_min", 60):
        return "Watchlist"
    return "Ignore for now"


def compute_universe_percentiles(
    stock_features_by_symbol: dict[str, dict[str, Any]],
    benchmark_perf: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Calculate cross-sectional return percentiles across the FULL valid selected universe."""
    rs_nifty_vals = sorted([
        f["relative_strength"]["rs_vs_nifty_5d"]
        for f in stock_features_by_symbol.values()
        if f.get("history_sessions", 0) >= 20 and f["relative_strength"]["rs_vs_nifty_5d"] is not None
    ])
    rs_bench_vals = sorted([
        f["relative_strength"]["rs_vs_benchmark_5d"]
        for f in stock_features_by_symbol.values()
        if f.get("history_sessions", 0) >= 20 and f["relative_strength"]["rs_vs_benchmark_5d"] is not None
    ])
    sec_rs_vals = sorted([
        b["rs_vs_nifty_5d"]
        for b in benchmark_perf.values()
        if b.get("benchmark_type") in {"SECTOR_INDEX", "SYNTHETIC_PEER_BASKET"} and b.get("rs_vs_nifty_5d") is not None
    ])

    def _pct_rank(val: float | None, sorted_arr: list[float]) -> float | None:
        if val is None or not sorted_arr:
            return None
        below = sum(1 for x in sorted_arr if x <= val)
        return round((below / len(sorted_arr)) * 100.0, 2)

    return {
        "rs_nifty_sorted": rs_nifty_vals,
        "rs_bench_sorted": rs_bench_vals,
        "sector_rs_sorted": sec_rs_vals,
        "pct_rank_fn": _pct_rank,
    }


def _classify_fno_buildup(price_1d: float | None, oi_change: int | None) -> str:
    if price_1d is None or oi_change is None or oi_change == 0:
        return "Neutral / No clear OI shift"
    if price_1d > 0 and oi_change > 0:
        return "Long build-up"
    if price_1d < 0 and oi_change > 0:
        return "Short build-up"
    if price_1d > 0 and oi_change < 0:
        return "Short covering"
    return "Long unwinding"


def evaluate_stock_and_build_report(
    *,
    member: dict[str, Any],
    features: dict[str, Any],
    benchmark_mapping: dict[str, Any],
    market_report: dict[str, Any],
    percentiles: dict[str, Any],
    cfg: LoadedSwingConfig,
    trade_date: date,
    surveillance: dict[str, Any] | None = None,
    derivatives: dict[str, Any] | None = None,
    corporate_events: list[dict[str, Any]] | None = None,
    deals: list[dict[str, Any]] | None = None,
    quote_spread_pct: float | None = None,
    trade_plan_preview: dict[str, Any] | None = None,
    portfolio_context: dict[str, Any] | None = None,
    corporate_events_feed_verified: bool = True,
    deals_feed_verified: bool = True,
    verified_corporate_feeds: list[str] | None = None,
    missing_corporate_feeds: list[str] | None = None,
    corporate_feed_run_ids: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run all hard gates, setup filters, exact 100-point scoring, and build mandatory Section 9 insight report."""
    raw_cfg = cfg.raw
    f_cfg = raw_cfg["filters"]
    s_cfg = raw_cfg["scoring"]
    r_cfg = raw_cfg["risk"]
    as_of = trade_date.isoformat()
    sym = member["symbol"]
    rules: list[RuleEvaluation] = []
    pct_rank = percentiles["pct_rank_fn"]

    def _add(
        rule_id: str,
        category: str,
        severity: str,
        passed: bool,
        observed: Any,
        threshold: Any,
        unit: str,
        msg: str,
        refs: list[str],
        reconsider: str,
    ) -> None:
        rules.append(
            RuleEvaluation(
                rule_id=rule_id,
                category=category,
                severity="PASS" if passed else severity,
                passed=passed,
                observed_value=observed,
                threshold=threshold,
                unit=unit,
                as_of=as_of,
                message=msg,
                source_refs=refs,
                reconsider_when="" if passed else reconsider,
            )
        )

    # =========================================================================
    # 1. HARD ELIGIBILITY GATES (ELIG-001 .. ELIG-010) & DATA COMPLETENESS
    # =========================================================================
    in_universe = bool(member.get("memberships"))
    _add(
        "ELIG-001", "eligibility", "BLOCK", in_universe,
        len(member.get("memberships") or []), 1, "index_count",
        "Stock is a verified member of the 10-index universe." if in_universe else "Stock is not in the active 10-index union.",
        ["universe_snapshot:active"], "Include only when admitted to one of the 10 configured Nifty indices.",
    )

    series = str(member.get("series") or "UNKNOWN").upper()
    sec_type = str(member.get("security_type") or "MAINBOARD_EQUITY").upper()
    inst_status = str(member.get("instrument_status") or "ACTIVE").upper()
    valid_series = (
        series in {"EQ", "BE"}
        and inst_status not in {"UNRESOLVED", "UNRESOLVED_INSTRUMENT", "UNSUPPORTED_ASSET_CLASS"}
        and "REIT" not in sec_type
        and "INVIT" not in sec_type
    )
    if valid_series:
        elig2_msg = f"Eligible NSE mainboard equity series ({series})."
    elif series == "RR" or "REIT" in sec_type:
        elig2_msg = (
            f"Unsupported non-equity instrument series '{series}' ({sec_type}): Real Estate Investment Trusts (REITs) "
            f"are excluded from the long-only mainboard cash-equity strategy (EQ/BE only); retained in the 501-constituent union for full index accountability."
        )
    else:
        elig2_msg = f"Unsupported series or unresolved instrument ({series}, {sec_type}, status={inst_status})."
    _add(
        "ELIG-002", "eligibility", "BLOCK", valid_series,
        f"{series} ({sec_type})", "EQ/BE (MAINBOARD_EQUITY)", "nse_series",
        elig2_msg,
        [f"instrument:{sym}"], "Reconsider only if listed as eligible NSE mainboard cash equity (EQ/BE).",
    )

    hist_n = int(features.get("history_sessions") or 0)
    min_hist = int(raw_cfg["universe"].get("minimum_history_sessions", 200))
    has_min_hist = hist_n >= min_hist
    has_bar_today = features.get("as_of_date") == as_of
    essential_data_complete = bool(member.get("instrument_id")) and hist_n >= 20 and has_bar_today

    if not has_min_hist:
        _add(
            "ELIG-003", "eligibility", "DATA_INCOMPLETE", False,
            hist_n, min_hist, "sessions",
            f"Only {hist_n} completed daily sessions available (minimum {min_hist} required for full 200-SMA history).",
            [f"daily_bars:{sym}"], f"Reconsider once at least {min_hist} completed sessions are ingested.",
        )
    else:
        _add("ELIG-003", "eligibility", "PASS", True, hist_n, min_hist, "sessions", f"Sufficient daily history ({hist_n} sessions).", [f"daily_bars:{sym}"], "")

    if not essential_data_complete:
        _add(
            "ELIG-007", "data_quality", "DATA_INCOMPLETE", False,
            features.get("as_of_date") or "MISSING", as_of, "trade_date",
            f"Essential market data missing or stale for {sym} (latest bar={features.get('as_of_date')}, expected={as_of}).",
            [f"daily_bars:{sym}"], f"Re-run after valid daily bar for {as_of} is ingested.",
        )
        _add(
            "DATA-001", "data_quality", "DATA_INCOMPLETE", False,
            "MISSING_OR_STALE", "FRESH", "status",
            f"Source daily history incomplete or stale for {sym} on {as_of}.",
            [f"daily_bars:{sym}"], "Ensure provider daily bar ingestion succeeds.",
        )
    else:
        _add("ELIG-007", "data_quality", "PASS", True, as_of, as_of, "trade_date", "Daily price bar is fresh and valid.", [f"daily_bars:{sym}"], "")

    # Liquidity median traded value >= ₹5 Cr
    med_tv = float((features.get("volume") or {}).get("median_traded_value_20d_inr") or 0.0)
    min_tv = float(f_cfg.get("minimum_median_traded_value_20d_inr", 50_000_000))
    _add(
        "ELIG-004", "liquidity", "REJECT", (med_tv >= min_tv) if essential_data_complete else False,
        round(med_tv / 1e7, 2), round(min_tv / 1e7, 2), "inr_crores",
        f"20D median traded value is ₹{med_tv / 1e7:.2f} Cr (>= ₹{min_tv / 1e7:.2f} Cr)."
        if med_tv >= min_tv else f"20D median traded value ₹{med_tv / 1e7:.2f} Cr is below ₹{min_tv / 1e7:.2f} Cr minimum.",
        [f"daily_bars:{sym}"], f"Reconsider when 20D median traded value reaches >= ₹{min_tv / 1e7:.2f} Cr.",
    )

    # Trading status & surveillance severity rules (do NOT blindly reject all ASM; inspect stage/T2T/GSM/PCA/suspended)
    surv = surveillance or {}
    is_suspended = bool(surv.get("suspended")) or member.get("instrument_status") in {"SUSPENDED", "DELISTED"}
    _add(
        "ELIG-005", "surveillance", "BLOCK", not is_suspended,
        "SUSPENDED" if is_suspended else "ACTIVE", "ACTIVE", "status",
        "Active normal trading status." if not is_suspended else "Security is suspended or delisted.",
        [f"surveillance:{sym}"], "Reconsider only when normal NSE trading resumes.",
    )

    severe_restriction_reasons: list[str] = []
    if surv.get("gsm_stage"):
        severe_restriction_reasons.append(f"GSM ({surv['gsm_stage']})")
    if surv.get("periodic_call_auction"):
        severe_restriction_reasons.append("Periodic Call Auction")
    if surv.get("trade_to_trade") or series == "BE":
        severe_restriction_reasons.append("Trade-to-Trade (T2T)")
    if surv.get("esm_flag"):
        severe_restriction_reasons.append("ESM")
    if surv.get("asm_stage") and any(s in str(surv["asm_stage"]).upper() for s in ("STAGE II", "STAGE 2", "STAGE III", "STAGE IV")):
        severe_restriction_reasons.append(f"Severe {surv['asm_stage']}")
    if surv.get("band_pct") is not None and float(surv["band_pct"]) <= 2.0:
        severe_restriction_reasons.append(f"Tight {surv['band_pct']}% price band")

    no_severe_surv = len(severe_restriction_reasons) == 0
    _add(
        "ELIG-006", "surveillance", "BLOCK", no_severe_surv,
        ", ".join(severe_restriction_reasons) if severe_restriction_reasons else "NONE", "NO_SEVERE_RESTRICTION", "surveillance",
        "No severe exchange surveillance restriction." if no_severe_surv else f"Blocked by exchange surveillance restriction: {', '.join(severe_restriction_reasons)}.",
        [f"surveillance:{sym}"], "Reconsider after exchange lifts severe surveillance / T2T restriction.",
    )

    # Event risk blackout: scheduled results within [trade_date - 1, trade_date + 1] or verified high-materiality negative event
    evts = corporate_events or []
    blackout_events = []
    positive_catalyst_tier = 0  # 0 none, 2 mild, 4 material official positive
    negative_event_block = False
    for ev in evts:
        ed = ev.get("event_date")
        if isinstance(ed, str):
            try:
                ed = date.fromisoformat(ed[:10])
            except ValueError:
                ed = None
        if ev.get("event_type") in {"RESULTS", "BOARD_MEETING_RESULTS", "QUARTERLY_RESULTS"} and ed is not None:
            blk_before = int(f_cfg.get("result_blackout_sessions_before", 1))
            blk_after = int(f_cfg.get("result_blackout_sessions_after", 1))
            win_start = default_calendar.add_trading_sessions(trade_date, -blk_after)
            win_end = default_calendar.add_trading_sessions(trade_date, blk_before)
            if win_start <= ed <= win_end:
                blackout_events.append(f"Results scheduled {ed.isoformat()}")
        if ev.get("sentiment") == "negative" and ev.get("materiality") == "high" and ev.get("verification_status") == "EXCHANGE_FILING":
            negative_event_block = True
            blackout_events.append(f"Material negative filing: {ev.get('title', '')[:60]}")
        if ev.get("sentiment") == "positive" and ev.get("verification_status") == "EXCHANGE_FILING":
            if ev.get("materiality") == "high":
                positive_catalyst_tier = max(positive_catalyst_tier, 4)
            else:
                positive_catalyst_tier = max(positive_catalyst_tier, 2)

    v_corp_feeds = sorted(set(str(x) for x in (verified_corporate_feeds or [])))
    m_corp_feeds = list(dict.fromkeys(str(x) for x in (missing_corporate_feeds or [])))
    corp_run_ids = dict(corporate_feed_run_ids or {})
    total_corp_feeds = len(v_corp_feeds) + len(m_corp_feeds)

    if not corporate_events_feed_verified:
        event_safe = False
        corporate_clearance_status = "AWAITING_CORPORATE_FEEDS"
        if v_corp_feeds and m_corp_feeds:
            obs_corp = f"PARTIAL ({len(v_corp_feeds)}/{total_corp_feeds} COMPLETE; MISSING: {', '.join(m_corp_feeds)})"
            msg_corp = (
                f"{len(v_corp_feeds)}/{total_corp_feeds} corporate event feeds COMPLETE ({', '.join(v_corp_feeds)}); "
                f"only {', '.join(m_corp_feeds)} is NOT_CONFIGURED (exchange WAF / unavailable). "
                "Dual-exchange event blackout clearance remains PROVISIONAL until missing feed is configured."
            )
            reconsider_corp = (
                f"Configure verified {', '.join(m_corp_feeds)} feed (or approve NSE-only clearance policy) before promoting provisional candidates."
            )
            corp_refs = (
                [f"corporate_events:{sym}"]
                + [f"fetch_run:{k}:{v}" for k, v in sorted(corp_run_ids.items())]
                + [f"missing_feed:{m}" for m in m_corp_feeds]
            )
        else:
            missing_lbl = ", ".join(m_corp_feeds) if m_corp_feeds else "NSE_ANNOUNCEMENTS, BSE_CORPORATE_FILINGS, NSE_FINANCIAL_RESULTS, NSE_BOARD_MEETINGS, NSE_CORPORATE_ACTIONS"
            obs_corp = "NOT_CONFIGURED"
            msg_corp = (
                f"Corporate event feeds are NOT_CONFIGURED ({missing_lbl}); event blackout clearance CANNOT be assumed from zero rows."
            )
            reconsider_corp = (
                "Configure verified NSE/BSE corporate announcements, financial results, board meetings, and corporate actions feeds before clearing trade plans."
            )
            corp_refs = [f"corporate_events:{sym}"] + [f"missing_feed:{m}" for m in m_corp_feeds]
        _add(
            "ELIG-009", "corporate_events", "DATA_INCOMPLETE", False,
            obs_corp, "VERIFIED_EXCHANGE_CALENDAR", "event_window",
            msg_corp,
            corp_refs,
            reconsider_corp,
        )
    else:
        event_safe = (len(blackout_events) == 0) and (not negative_event_block)
        corporate_clearance_status = "CLEARED" if event_safe else "BLOCKED"
        corp_refs = [f"corporate_events:{sym}"] + [f"fetch_run:{k}:{v}" for k, v in sorted(corp_run_ids.items())]
        _add(
            "ELIG-009", "corporate_events", "BLOCK", event_safe,
            "; ".join(blackout_events) if blackout_events else "CLEAR", "NO_EVENT_BLACKOUT", "event_window",
            "No results blackout or high-materiality negative filing." if event_safe else f"Blocked due to event risk: {'; '.join(blackout_events)}.",
            corp_refs, "Reconsider after the scheduled results blackout window (+1 session post-results).",
        )

    # Spread check (ELIG-010): only evaluate if live quote spread exists; never fabricate
    max_spread = float(f_cfg.get("preferred_max_spread_pct", 0.20))
    if quote_spread_pct is not None:
        spread_ok = quote_spread_pct <= max_spread
        _add(
            "ELIG-010", "liquidity", "REJECT", spread_ok,
            round(quote_spread_pct, 4), max_spread, "percent",
            f"Observed bid-ask spread {quote_spread_pct:.3f}% within {max_spread:.2f}% limit." if spread_ok else f"Bid-ask spread {quote_spread_pct:.3f}% exceeds {max_spread:.2f}% limit.",
            [f"quote:{sym}"], f"Reconsider when bid-ask spread tightens <= {max_spread:.2f}%.",
        )

    # Market Regime Gate (MKT-001)
    market_risk_off = bool(market_report.get("risk_off_block_active"))
    _add(
        "MKT-001", "market_regime", "BLOCK", not market_risk_off,
        market_report.get("regime"), "NOT_RISK_OFF", "regime",
        f"Market regime is {market_report.get('regime')} (long entries permitted)." if not market_risk_off else "Market regime is RISK_OFF — all new long entries are blocked.",
        ["market_regime:NIFTY_50"], "Reconsider when Nifty 50 trend and selected-universe breadth recover out of RISK_OFF.",
    )

    # =========================================================================
    # 2. BULLISH DAILY SETUP FILTERS (SETUP-001 .. SETUP-011)
    # =========================================================================
    rets = features.get("returns") or {}
    rs = features.get("relative_strength") or {}
    ma = features.get("moving_averages") or {}
    bk = features.get("breakout") or {}
    ps = features.get("price_structure") or {}
    vol = features.get("volume") or {}
    deliv = features.get("delivery") or {}

    bench_id = benchmark_mapping["primary_benchmark_id"]
    bench_type = benchmark_mapping["benchmark_type"]
    bench_is_proxy = bool(benchmark_mapping["is_proxy"])
    bench_info = (market_report.get("benchmark_performance") or {}).get(bench_id) or {}
    bench_rs_5d = bench_info.get("rs_vs_nifty_5d")

    r5 = rets.get("5d")
    setup_001 = (r5 is not None and r5 > 0)
    _add(
        "SETUP-001", "momentum", "REJECT", setup_001,
        round(r5 * 100.0, 2) if r5 is not None else None, "> 0.0%", "percent",
        f"Positive 5-day return ({r5 * 100:.2f}%)." if setup_001 else f"5-day return is {f'{r5 * 100:.2f}%' if r5 is not None else 'N/A'} (must be > 0%).",
        [f"daily_bars:{sym}"], "Reconsider when 5-session return turns strictly positive.",
    )

    rs_nifty_5d = rs.get("rs_vs_nifty_5d")
    setup_002 = (rs_nifty_5d is not None and rs_nifty_5d > 0)
    _add(
        "SETUP-002", "relative_strength", "REJECT", setup_002,
        round(rs_nifty_5d * 100.0, 2) if rs_nifty_5d is not None else None, "> 0.0%", "percentage_points",
        f"Stock outperformed Nifty 50 by +{rs_nifty_5d * 100:.2f}pp over 5 sessions." if setup_002 else f"Stock underperformed Nifty 50 over 5 sessions ({f'{rs_nifty_5d * 100:.2f}pp' if rs_nifty_5d is not None else 'N/A'}).",
        [f"daily_bars:{sym}", "index_bars:NIFTY_50"], "Reconsider once 5D excess return vs Nifty 50 turns positive.",
    )

    if bench_is_proxy:
        setup_003 = True  # Explicitly permitted proxy per Section 0.2 & 6.2, flagged with warning & capped at 8/15
        _add(
            "DATA-004", "sector_benchmark", "WARNING", False,
            bench_id, "SECTOR_INDEX_OR_3_PEERS", "benchmark_type",
            f"Parent-index proxy ({bench_id}) used because fewer than 3 in-universe industry peers exist; sector score capped at 8/15.",
            [f"benchmark:{bench_id}"], "True sector outperformance requires a selected sector index or >=3 industry peers.",
        )
    else:
        setup_003 = (bench_rs_5d is not None and bench_rs_5d > 0)
        _add(
            "SETUP-003", "sector_benchmark", "REJECT", setup_003,
            round(bench_rs_5d * 100.0, 2) if bench_rs_5d is not None else None, "> 0.0%", "percentage_points",
            f"Primary benchmark {bench_id} outperformed Nifty 50 by +{bench_rs_5d * 100:.2f}pp (5D)." if setup_003 else f"Primary benchmark {bench_id} underperformed Nifty 50 ({f'{bench_rs_5d * 100:.2f}pp' if bench_rs_5d is not None else 'N/A'}).",
            [f"benchmark:{bench_id}", "index_bars:NIFTY_50"], f"Reconsider when {bench_id} outperforms Nifty 50 over 5 sessions.",
        )

    setup_004 = bool(ma.get("close_above_ema20"))
    _add(
        "SETUP-004", "trend", "REJECT", setup_004,
        features.get("last_close"), ma.get("ema_20"), "inr",
        f"Daily close ₹{features.get('last_close')} is above 20 EMA ₹{ma.get('ema_20')}." if setup_004 else f"Daily close ₹{features.get('last_close')} is not above 20 EMA ₹{ma.get('ema_20')}.",
        [f"daily_bars:{sym}"], "Reconsider after daily close reclaims 20 EMA.",
    )

    setup_005 = bool(ma.get("ema20_rising"))
    _add(
        "SETUP-005", "trend", "REJECT", setup_005,
        "RISING" if setup_005 else "FLAT_OR_FALLING", "RISING_5D", "slope",
        "20 EMA is rising over the last 5 sessions." if setup_005 else "20 EMA is flat or falling over the last 5 sessions.",
        [f"daily_bars:{sym}"], "Reconsider when 20 EMA slope turns upward over 5 sessions.",
    )

    setup_006 = bool(bk.get("is_confirmed_breakout"))
    is_pre_bk = bool(bk.get("is_pre_breakout"))
    _add(
        "SETUP-006", "breakout", "REJECT", setup_006,
        bk.get("best_breakout_type") or ("PRE_BREAKOUT" if is_pre_bk else "NONE"), "CONFIRMED_DAILY_BREAKOUT", "breakout_state",
        f"Confirmed daily breakout ({bk.get('best_breakout_type')}) above ₹{bk.get('active_breakout_ref')}."
        if setup_006 else (
            f"Pre-breakout proximity ({bk.get('distance_to_breakout_pct')}% from ₹{bk.get('active_breakout_ref')}) — watch only, not confirmed."
            if is_pre_bk else f"No confirmed daily breakout above prior high reference (₹{bk.get('active_breakout_ref')})."
        ),
        [f"daily_bars:{sym}"], "Reconsider only after a daily close above the prior high reference by the configured buffer.",
    )

    vol_ratio = vol.get("volume_ratio_20d")
    vol_min = float(f_cfg.get("breakout_volume_ratio_min", 1.5))
    setup_007 = (vol_ratio is not None and vol_ratio >= vol_min)
    _add(
        "SETUP-007", "volume", "REJECT", setup_007,
        round(vol_ratio, 2) if vol_ratio is not None else None, vol_min, "ratio_20d",
        f"Breakout relative volume {vol_ratio:.2f}x meets >= {vol_min:.2f}x baseline." if setup_007 else f"Volume ratio {f'{vol_ratio:.2f}x' if vol_ratio is not None else 'N/A'} is below required {vol_min:.2f}x prior 20D average.",
        [f"daily_bars:{sym}"], f"Reconsider on a confirmed breakout with >= {vol_min:.2f}x prior 20D average volume.",
    )

    deliv_avail = bool(deliv.get("available"))
    deliv_ratio = deliv.get("delivery_ratio_20d")
    if deliv_avail and deliv_ratio is not None:
        setup_008 = deliv_ratio >= 1.0
        _add(
            "SETUP-008", "delivery", "REJECT", setup_008,
            round(deliv_ratio, 2), 1.0, "ratio_vs_own_20d_median",
            f"Delivery % ({deliv.get('today_delivery_pct')}%) is {deliv_ratio:.2f}x stock's own 20D median ({deliv.get('prior_20d_median_pct')}%)."
            if setup_008 else f"Delivery % ({deliv.get('today_delivery_pct')}%) is {deliv_ratio:.2f}x, below stock's own 20D median ({deliv.get('prior_20d_median_pct')}%).",
            [f"delivery_daily:{sym}"], "Reconsider when official delivery % exceeds the stock's own 20-session median.",
        )
    else:
        setup_008 = True  # Missing optional/pending delivery does NOT get bullish credit and lowers data_coverage_pct
        _add(
            "DATA-003", "delivery", "WARNING", False,
            "UNAVAILABLE", "OFFICIAL_DELIVERY", "status",
            "Official NSE delivery record unavailable for baseline comparison; zero delivery points awarded.",
            [f"delivery_daily:{sym}"], "Await official NSE security-wise delivery publication.",
        )

    setup_009 = bool(ps.get("hh_hl_positive"))
    _add(
        "SETUP-009", "price_structure", "REJECT", setup_009,
        f"HH={ps.get('higher_high')}, HL={ps.get('higher_low')}", "HH=True, HL=True", "structure",
        "Higher-high and higher-low structure confirmed (5-session non-overlapping windows)." if setup_009 else f"Price structure incomplete (HH={ps.get('higher_high')}, HL={ps.get('higher_low')}).",
        [f"daily_bars:{sym}"], "Reconsider when both 5-session higher-high and higher-low structure turn positive.",
    )

    dist_pct = bk.get("distance_to_breakout_pct")
    max_ext = float(f_cfg.get("no_chase_max_pct_above_breakout_reference", 2.0))
    setup_010 = (dist_pct is not None and dist_pct <= max_ext)
    _add(
        "SETUP-010", "extension", "REJECT", setup_010,
        round(dist_pct, 2) if dist_pct is not None else None, f"<= {max_ext}%", "percent",
        f"Price extension ({dist_pct:.2f}%) within no-chase limit (<= {max_ext:.1f}%)." if setup_010 else f"Price is overextended ({f'{dist_pct:.2f}%' if dist_pct is not None else 'N/A'}) beyond no-chase cap ({max_ext:.1f}%).",
        [f"daily_bars:{sym}"], f"Do not chase; wait for a fresh valid base and breakout within {max_ext:.1f}%.",
    )

    failed_bk = bool(bk.get("failed_breakout_detected"))
    _add(
        "SETUP-011", "breakout", "REJECT", not failed_bk,
        "FAILED_BREAKOUT" if failed_bk else "INTACT", "INTACT", "breakout_validity",
        "No failed-breakout invalidation detected." if not failed_bk else "Failed breakout detected (price rejected back below breakout reference).",
        [f"daily_bars:{sym}"], "Reconsider only after a fresh confirmed close above resistance.",
    )

    # Risk rules from trade_plan_preview (RISK-001 .. RISK-008)
    risk_passed = True
    if trade_plan_preview is not None:
        for rr in trade_plan_preview.get("risk_rules", []):
            _add(
                rr["rule_id"], "risk", rr.get("severity", "REJECT"), rr["passed"],
                rr.get("observed_value"), rr.get("threshold"), rr.get("unit", ""),
                rr["message"], rr.get("source_refs", [f"trade_plan:{sym}"]), rr.get("reconsider_when", ""),
            )
            if not rr["passed"]:
                risk_passed = False

    # =========================================================================
    # 3. FIXED 100-POINT SCORING MODEL (10 + 15 + 15 + 25 + 15 + 10 + 10 = 100)
    # =========================================================================
    # A. Market Condition (10)
    cat_market_pts = float(market_report.get("market_score", 0.0))

    # B. Sector / Peer Strength (15; capped at 8 if PARENT_INDEX_PROXY!)
    sec_pct_rank = pct_rank(bench_rs_5d, percentiles["sector_rs_sorted"])
    if bench_rs_5d is None or bench_rs_5d <= 0:
        b_rs_pts = 0.0
    elif sec_pct_rank is not None and sec_pct_rank >= 75.0:
        b_rs_pts = 7.0
    elif sec_pct_rank is not None and sec_pct_rank >= 50.0:
        b_rs_pts = 5.0
    else:
        b_rs_pts = 3.0

    b_above20 = bool(bench_info.get("above_ema20"))
    b_above50 = bool(bench_info.get("above_ema50"))
    b_ema20_up = bool(bench_info.get("ema20_rising"))
    b_trend_pts = 4.0 if (b_above20 and b_ema20_up and b_above50) else (2.0 if (b_above20 or b_above50) else 0.0)

    b_peers_pct = float(bench_info.get("peers_above_ema20_pct") or 0.0)
    b_adv = int(bench_info.get("advances") or 0)
    b_dec = int(bench_info.get("declines") or 0)
    b_part_pts = 4.0 if (b_peers_pct > 0.60 and b_adv >= b_dec) else (2.0 if b_peers_pct >= 0.40 else 0.0)

    cat_sector_raw = b_rs_pts + b_trend_pts + b_part_pts
    proxy_cap = float(s_cfg.get("sector_proxy_max_points", 8))
    cat_sector_pts = min(cat_sector_raw, proxy_cap) if bench_is_proxy else cat_sector_raw

    # C. Individual Stock Relative Strength (15)
    rs_nifty_pct_rank = pct_rank(rs_nifty_5d, percentiles["rs_nifty_sorted"])
    if rs_nifty_5d is None or rs_nifty_5d <= 0:
        c_nifty_pts = 0.0
    elif rs_nifty_pct_rank is not None and rs_nifty_pct_rank >= 75.0:
        c_nifty_pts = 7.0
    elif rs_nifty_pct_rank is not None and rs_nifty_pct_rank >= 50.0:
        c_nifty_pts = 5.0
    else:
        c_nifty_pts = 3.0

    rs_bench_5d = rs.get("rs_vs_benchmark_5d")
    rs_bench_pct_rank = pct_rank(rs_bench_5d, percentiles["rs_bench_sorted"])
    if rs_bench_5d is None or rs_bench_5d <= 0:
        c_bench_pts = 0.0
    elif rs_bench_pct_rank is not None and rs_bench_pct_rank >= 50.0:
        c_bench_pts = 5.0
    else:
        c_bench_pts = 3.0

    r3, r10 = rets.get("3d"), rets.get("10d")
    pos_3 = r3 is not None and r3 > 0
    pos_10 = r10 is not None and r10 > 0
    c_mom_pts = 3.0 if (pos_3 and pos_10) else (1.0 if (pos_3 or pos_10) else 0.0)
    cat_rs_pts = c_nifty_pts + c_bench_pts + c_mom_pts

    # D. Trend & Breakout Setup (25)
    btype = bk.get("best_breakout_type")
    d_bk_pts = 10.0 if btype in {"HIGH_52W", "HIGH_50D"} else (8.0 if btype in {"HIGH_20D", "RANGE_5_20D"} else 0.0)

    cir = float(bk.get("close_in_range_pct") or 0.0)
    if setup_006 and cir >= 65.0:
        d_acc_pts = 5.0
    elif setup_006:
        d_acc_pts = 2.0
    else:
        d_acc_pts = 0.0

    d_ema20_pts = 4.0 if (setup_004 and setup_005) else (2.0 if (setup_004 and ma.get("ema20_flat")) else 0.0)
    d_ema50_pts = 3.0 if (ma.get("close_above_ema50") and ma.get("ema50_rising")) else (1.0 if ma.get("close_above_ema50") else 0.0)
    d_hhhl_pts = 3.0 if setup_009 else (1.0 if (ps.get("higher_high") or ps.get("higher_low")) else 0.0)
    cat_trend_pts = d_bk_pts + d_acc_pts + d_ema20_pts + d_ema50_pts + d_hhhl_pts

    # E. Volume & Delivery (15) — NEVER fabricate or redistribute if delivery feed failed!
    if vol_ratio is not None and vol_ratio >= 2.0:
        e_vol_pts = 8.0
    elif vol_ratio is not None and vol_ratio >= 1.5:
        e_vol_pts = 6.0
    elif vol_ratio is not None and vol_ratio >= 1.2:
        e_vol_pts = 3.0
    else:
        e_vol_pts = 0.0

    price_pos = (rets.get("1d") or 0.0) > 0
    if deliv_avail and deliv_ratio is not None:
        if deliv_ratio >= 1.20 and price_pos:
            e_deliv_pts = 5.0
        elif deliv_ratio >= 1.00:
            e_deliv_pts = 3.0
        else:
            e_deliv_pts = 0.0
    else:
        e_deliv_pts = 0.0  # Source unavailable -> zero credit, lowers data_coverage_pct

    obv_t = vol.get("obv_trend")
    e_obv_pts = 2.0 if obv_t == "RISING" else (1.0 if obv_t == "FLAT" else 0.0)
    cat_vol_pts = e_vol_pts + e_deliv_pts + e_obv_pts

    # F. Liquidity & Risk (10)
    if med_tv >= 200_000_000:  # >= ₹20 Cr
        f_tv_pts = 4.0
    elif med_tv >= 100_000_000:  # ₹10–20 Cr
        f_tv_pts = 3.0
    elif med_tv >= 50_000_000:  # ₹5–10 Cr
        f_tv_pts = 2.0
    else:
        f_tv_pts = 0.0

    if quote_spread_pct is not None:
        f_spread_pts = 2.0 if quote_spread_pct <= 0.10 else (1.0 if quote_spread_pct <= 0.20 else 0.0)
    else:
        f_spread_pts = 0.0  # Unavailable quote spread -> zero credit (never fabricate!)

    stop_dist_pct = (trade_plan_preview or {}).get("stop_distance_pct")
    real_r = (trade_plan_preview or {}).get("realistic_r")
    min_stop_d = float(r_cfg.get("min_stop_distance_pct", 0.35))
    max_stop_d = float(r_cfg.get("max_stop_distance_pct", 2.50))
    if stop_dist_pct is not None and min_stop_d <= stop_dist_pct <= max_stop_d:
        f_stop_pts = 2.0 if (0.50 <= stop_dist_pct <= 2.20) else 1.0
    else:
        f_stop_pts = 0.0

    if real_r is not None and real_r >= 2.0:
        f_rr_pts = 2.0
    elif real_r is not None and real_r >= 1.5:
        f_rr_pts = 1.0
    else:
        f_rr_pts = 0.0
    cat_liq_pts = f_tv_pts + f_spread_pts + f_stop_pts + f_rr_pts

    # G. Catalyst & Positioning (10) — NEVER award free points or amplify missing corporate feeds!
    g_cat_raw = float(positive_catalyst_tier) if corporate_events_feed_verified else 0.0  # max 4
    g_evt_raw = (2.0 if event_safe else 0.0) if corporate_events_feed_verified else 0.0  # max 2

    deriv = derivatives or {}
    fno_applicable = bool(deriv.get("fno_applicable"))
    fno_buildup = _classify_fno_buildup(rets.get("1d"), deriv.get("oi_change")) if fno_applicable else "N/A (Cash-only equity)"
    if fno_applicable:
        basis = deriv.get("futures_basis_pct") or 0.0
        if fno_buildup == "Long build-up" and basis >= 0:
            g_fno_raw = 2.0
        elif fno_buildup in {"Long build-up", "Short covering"}:
            g_fno_raw = 1.0
        else:
            g_fno_raw = 0.0
    else:
        g_fno_raw = None  # N/A by definition -> redistribute 2 pts ONLY when corporate & deal feeds are verified!

    stock_deals = deals or []
    buy_deals = sum(d.get("quantity", 0) for d in stock_deals if d.get("side") == "BUY")
    sell_deals = sum(d.get("quantity", 0) for d in stock_deals if d.get("side") == "SELL")
    if not deals_feed_verified:
        g_deal_raw = 0.0
    elif buy_deals > sell_deals and buy_deals > 0:
        g_deal_raw = 2.0
    elif sell_deals > buy_deals and sell_deals > 0:
        g_deal_raw = 0.0
    else:
        g_deal_raw = 1.0  # Verified official deal feed present with zero adverse deals

    if g_fno_raw is None and corporate_events_feed_verified and deals_feed_verified:
        # Redistribute F&O's 2 pts proportionally across remaining 8 verified pts in Catalyst category ONLY (factor = 10/8 = 1.25)
        cat_catalyst_pts = round(min(10.0, (g_cat_raw + g_evt_raw + g_deal_raw) * (10.0 / 8.0)), 2)
        fno_redistribution_note = "F&O N/A (cash-only stock); 2 F&O points redistributed proportionally within Catalyst category (factor 1.25x)."
    else:
        cat_catalyst_pts = round(g_cat_raw + g_evt_raw + (g_fno_raw or 0.0) + g_deal_raw, 2)
        if not corporate_events_feed_verified:
            missing_lbl = ", ".join(m_corp_feeds) if m_corp_feeds else "ALL_CORPORATE_FEEDS"
            prefix_lbl = (
                f"Partial corporate clearance ({len(v_corp_feeds)}/{total_corp_feeds} COMPLETE; missing: {missing_lbl})"
                if v_corp_feeds
                else f"Corporate announcement & results feeds NOT_CONFIGURED ({missing_lbl})"
            )
            fno_redistribution_note = (
                f"{prefix_lbl}: verified_positive_catalyst (0/4) and "
                "event_calendar_safety (0/2) awarded 0 pts with NO redistribution inflation."
            )
        else:
            fno_redistribution_note = None

    technical_provisional_score = round(
        cat_market_pts + cat_sector_pts + cat_rs_pts + cat_trend_pts + cat_vol_pts + cat_liq_pts,
        2,
    )
    total_score = round(technical_provisional_score + cat_catalyst_pts, 2)

    # Data Coverage Percentage (explicitly reflects missing optional/essential/corporate feeds!)
    coverage_checks = [
        essential_data_complete,
        has_min_hist,
        deliv_avail,
        not bench_is_proxy,
        quote_spread_pct is not None,
        surveillance is not None,
        derivatives is not None,
        corporate_events_feed_verified,
    ]
    data_coverage_pct = round((sum(1 for c in coverage_checks if c) / len(coverage_checks)) * 100.0, 1)

    score_breakdown = {
        "total_score": total_score,
        "max_score": 100,
        "technical_provisional_score": technical_provisional_score,
        "technical_provisional_max": 90,
        "catalyst_positioning_score": cat_catalyst_pts,
        "corporate_events_feed_verified": corporate_events_feed_verified,
        "corporate_clearance_status": corporate_clearance_status,
        "heuristic_disclaimer": "Illustrative fixed-weight ranking heuristic (NOT a win probability or guaranteed return).",
        "categories": {
            "market_condition": {
                "earned": cat_market_pts, "max": 10,
                "subfeatures": market_report.get("market_score_breakdown") or {},
            },
            "sector_peer_strength": {
                "earned": cat_sector_pts, "max": 15,
                "proxy_capped": bench_is_proxy,
                "raw_before_cap": cat_sector_raw,
                "subfeatures": {
                    "benchmark_5d_excess_return": {"earned": b_rs_pts, "max": 7, "observed": bench_rs_5d, "percentile": sec_pct_rank},
                    "benchmark_trend": {"earned": b_trend_pts, "max": 4},
                    "peer_participation": {"earned": b_part_pts, "max": 4, "peers_above_ema20_pct": b_peers_pct},
                },
            },
            "individual_relative_strength": {
                "earned": cat_rs_pts, "max": 15,
                "subfeatures": {
                    "5d_excess_vs_nifty": {"earned": c_nifty_pts, "max": 7, "observed": rs_nifty_5d, "percentile": rs_nifty_pct_rank},
                    "5d_excess_vs_benchmark": {"earned": c_bench_pts, "max": 5, "observed": rs_bench_5d, "percentile": rs_bench_pct_rank},
                    "3d_10d_consistency": {"earned": c_mom_pts, "max": 3, "r3d": r3, "r10d": r10},
                },
            },
            "trend_breakout_setup": {
                "earned": cat_trend_pts, "max": 25,
                "subfeatures": {
                    "breakout_quality": {"earned": d_bk_pts, "max": 10, "breakout_type": btype},
                    "close_acceptance": {"earned": d_acc_pts, "max": 5, "close_in_range_pct": cir},
                    "ema20_trend": {"earned": d_ema20_pts, "max": 4},
                    "ema50_trend": {"earned": d_ema50_pts, "max": 3},
                    "hh_hl_structure": {"earned": d_hhhl_pts, "max": 3},
                },
            },
            "volume_delivery": {
                "earned": cat_vol_pts, "max": 15,
                "subfeatures": {
                    "breakout_relative_volume": {"earned": e_vol_pts, "max": 8, "observed": vol_ratio},
                    "delivery_vs_own_20d_median": {"earned": e_deliv_pts, "max": 5, "observed": deliv_ratio, "available": deliv_avail},
                    "obv_trend": {"earned": e_obv_pts, "max": 2, "observed": obv_t},
                },
            },
            "liquidity_risk": {
                "earned": cat_liq_pts, "max": 10,
                "subfeatures": {
                    "median_traded_value_20d": {"earned": f_tv_pts, "max": 4, "inr_cr": round(med_tv / 1e7, 2)},
                    "spread_execution_quality": {"earned": f_spread_pts, "max": 2, "spread_pct": quote_spread_pct},
                    "stop_distance": {"earned": f_stop_pts, "max": 2, "stop_distance_pct": stop_dist_pct},
                    "realistic_reward_r": {"earned": f_rr_pts, "max": 2, "realistic_r": real_r},
                },
            },
            "catalyst_positioning": {
                "earned": cat_catalyst_pts, "max": 10,
                "redistribution_note": fno_redistribution_note,
                "subfeatures": {
                    "verified_positive_catalyst": {
                        "earned": g_cat_raw,
                        "max": 4,
                        "status": "VERIFIED" if corporate_events_feed_verified else ("PARTIAL_NSE_ONLY" if v_corp_feeds else "NOT_CONFIGURED"),
                    },
                    "event_calendar_safety": {
                        "earned": g_evt_raw,
                        "max": 2,
                        "status": ("CLEAR" if event_safe else "BLOCKED") if corporate_events_feed_verified else ("PARTIAL_MISSING_BSE" if v_corp_feeds else "NOT_CONFIGURED"),
                    },
                    "fno_positioning": {"earned": g_fno_raw, "max": 2, "applicable": fno_applicable, "status": "N/A" if not fno_applicable else fno_buildup},
                    "bulk_block_deals": {
                        "earned": g_deal_raw,
                        "max": 2,
                        "deal_count": len(stock_deals),
                        "status": "VERIFIED" if deals_feed_verified else "NOT_CONFIGURED",
                    },
                },
            },
        },
    }

    # =========================================================================
    # 4. TERMINAL STATE RESOLUTION (Hard Gates ALWAYS Override Score!)
    # =========================================================================
    rules.sort(key=_severity_sort_key)
    failed_blocks = [r for r in rules if not r.passed and r.severity == "BLOCK"]
    failed_data = [r for r in rules if not r.passed and r.severity == "DATA_INCOMPLETE"]
    failed_rejects = [r for r in rules if not r.passed and r.severity == "REJECT"]

    all_daily_setup_ok = all([
        setup_001, setup_002, setup_003, setup_004, setup_005,
        setup_006, setup_007, setup_008, setup_009, setup_010, not failed_bk,
    ])
    good_min = float(s_cfg["bands"].get("good_candidate_min", 75))
    watch_min = float(s_cfg["bands"].get("watchlist_min", 60))
    provisional_tech_min = round(good_min * 0.90, 2)  # 67.5/90 equivalent when /10 corporate feeds are NOT_CONFIGURED

    failed_hard_rejects = [
        r for r in failed_rejects
        if r.rule_id.startswith("ELIG-") or r.rule_id.startswith("RISK-")
    ]

    elig_002_failed = any(r.rule_id == "ELIG-002" for r in failed_blocks)

    if not in_universe:
        state = "NOT_IN_UNIVERSE"
    elif elig_002_failed:
        # Unsupported asset class / non-EQ series (e.g. NSE 'RR' REITs BIRET/BAGMANE/EMBASSY)
        # is structurally BLOCKED by ELIG-002 rather than DATA_INCOMPLETE.
        state = "BLOCKED"
    elif not essential_data_complete:
        state = "DATA_INCOMPLETE"
    elif failed_blocks:
        state = "BLOCKED"
    elif not has_min_hist:
        state = "DATA_INCOMPLETE"
    elif all_daily_setup_ok and risk_passed and (not failed_rejects):
        if corporate_events_feed_verified and total_score >= good_min:
            if (trade_plan_preview or {}).get("intraday_triggered"):
                state = "ENTRY_READY"
            else:
                state = "TRADE_CANDIDATE"
        elif (not corporate_events_feed_verified) and technical_provisional_score >= provisional_tech_min:
            # Technically qualified on all price/volume/delivery/risk gates, but corporate event feeds are NOT_CONFIGURED!
            # NEVER promote to cleared TRADE_CANDIDATE or create cleared trade plan without corporate clearance!
            state = "PROVISIONAL_CANDIDATE"
        elif total_score >= watch_min:
            state = "WATCHLIST"
        else:
            state = "REJECTED"
    elif failed_hard_rejects:
        state = "REJECTED"
    elif is_pre_bk and setup_001 and setup_002 and setup_004 and setup_005 and (not failed_blocks):
        state = "PRE_BREAKOUT_WATCHLIST"
    elif total_score >= watch_min and (setup_004 and setup_001) and (not failed_blocks) and (not bk.get("is_confirmed_breakout")):
        state = "WATCHLIST"
    elif failed_rejects:
        state = "REJECTED"
    else:
        state = "NO_SETUP"

    # Build deterministic, non-generic human explanation strictly from measured rule results
    failed_non_warn = [r for r in rules if not r.passed and r.severity in {"BLOCK", "DATA_INCOMPLETE", "REJECT"}]
    if state in {"ENTRY_READY", "TRADE_CANDIDATE"}:
        decision_summary = (
            f"{state} — Score {total_score:.1f}/100 ({_score_band(total_score, s_cfg['bands'])}). "
            f"Confirmed {btype} breakout above ₹{bk.get('active_breakout_ref')}, 5D RS vs Nifty +{rs_nifty_5d * 100:.2f}pp, "
            f"volume {vol_ratio:.2f}x 20D avg, close > rising 20 EMA, HH/HL positive, realistic reward {real_r:.2f}R. "
            f"Corporate calendar verified clear."
        )
    elif state == "PROVISIONAL_CANDIDATE":
        corp_gap = (
            f"missing: {', '.join(m_corp_feeds)} ({len(v_corp_feeds)}/{total_corp_feeds} NSE feeds COMPLETE)"
            if (v_corp_feeds and m_corp_feeds)
            else "mandatory corporate announcements/results feeds are NOT_CONFIGURED"
        )
        decision_summary = (
            f"PROVISIONAL_CANDIDATE (Awaiting Corporate Event Clearance) — Technical {technical_provisional_score:.1f}/90 + "
            f"Verified Positioning {cat_catalyst_pts:.1f}/10 = {total_score:.1f}/100. "
            f"Confirmed {btype} breakout above ₹{bk.get('active_breakout_ref')}, 5D RS vs Nifty +{rs_nifty_5d * 100:.2f}pp, "
            f"volume {vol_ratio:.2f}x, realistic reward {real_r:.2f}R. "
            f"NOT CLEARED FOR TRADE PLAN: {corp_gap} (ELIG-009)."
        )
    elif state == "PRE_BREAKOUT_WATCHLIST":
        decision_summary = (
            f"Pre-Breakout Watchlist — Technical {technical_provisional_score:.1f}/90 (Total {total_score:.1f}/100). "
            f"Bullish trend & relative strength active, trading {abs(dist_pct or 0.0):.2f}% below breakout reference ₹{bk.get('active_breakout_ref')}. "
            f"No entry plan until daily close confirms breakout."
        )
    else:
        reasons_txt = " ".join(f"{r.message} ({r.rule_id})." for r in failed_non_warn[:4])
        reconsider_txt = " ".join(r.reconsider_when for r in failed_non_warn[:2] if r.reconsider_when)
        decision_summary = f"{state} — Score {total_score:.1f}/100 (Tech {technical_provisional_score:.1f}/90). {reasons_txt} {reconsider_txt}".strip()

    # =========================================================================
    # 5. MANDATORY SECTION 9 STOCK-SPECIFIC INSIGHT REPORT (FOR EVERY STOCK!)
    # =========================================================================
    insight_report = {
        "header_and_decision": {
            "symbol": sym,
            "company_name": member["company_name"],
            "isin": member.get("isin"),
            "series": member.get("series") or "UNKNOWN",
            "security_type": member.get("security_type") or "MAINBOARD_EQUITY",
            "instrument_status": member.get("instrument_status") or "ACTIVE",
            "provider_instrument_key": member.get("provider_instrument_key"),
            "index_memberships": member.get("memberships") or [],
            "industry": member.get("industry"),
            "primary_benchmark_id": bench_id,
            "benchmark_type": bench_type,
            "benchmark_mapping_reason": benchmark_mapping["mapping_reason"],
            "as_of_date": as_of,
            "strategy_id": cfg.strategy_id,
            "strategy_version": cfg.strategy_version,
            "config_hash": cfg.config_hash,
            "history_sessions": hist_n,
            "min_history_checks": features.get("min_history_checks") or {
                "sessions_available": hist_n,
                "ema_20_ready": hist_n >= 20,
                "ema_50_ready": hist_n >= 50,
                "sma_200_ready": hist_n >= 200,
                "breakout_252d_ready": hist_n >= 253,
                "universal_eligibility_ready": hist_n >= min_hist,
            },
            "score": total_score,
            "technical_provisional_score": technical_provisional_score,
            "catalyst_positioning_score": cat_catalyst_pts,
            "corporate_events_feed_verified": corporate_events_feed_verified,
            "corporate_clearance_status": corporate_clearance_status,
            "score_band": "Provisional (Awaiting Corporate Feeds)" if state == "PROVISIONAL_CANDIDATE" else _score_band(total_score, s_cfg["bands"]),
            "state": state,
            "data_coverage_pct": data_coverage_pct,
            "essential_data_complete": essential_data_complete,
            "decision_summary": decision_summary,
        },
        "data_lineage_and_versions": {
            "as_of_date": as_of,
            "strategy_id": cfg.strategy_id,
            "strategy_version": cfg.strategy_version,
            "feature_engine_version": "nse_swing_features_v1.0.0",
            "config_hash": cfg.config_hash,
            "data_coverage_pct": data_coverage_pct,
            "corporate_feed_run_ids": corp_run_ids,
        },
        "market_and_sector_context": {
            "nifty_regime": market_report.get("regime"),
            "market_score": cat_market_pts,
            "selected_universe_breadth": market_report.get("selected_universe_breadth"),
            "primary_benchmark_performance": bench_info,
            "is_parent_proxy": bench_is_proxy,
            "peer_symbols": benchmark_mapping.get("peer_symbols") or [],
        },
        "price_and_momentum": {
            "last_close": features.get("last_close"),
            "returns": rets,
            "relative_strength": rs,
            "moving_averages": ma,
            "supporting_momentum": features.get("supporting_momentum"),
            "price_structure": ps,
        },
        "setup_and_breakout": bk,
        "volume_and_delivery": {
            "volume": vol,
            "delivery": deliv,
        },
        "support_resistance_context": {
            "disclaimer": "Approximate reference levels only — NOT guaranteed support/resistance and NOT standalone trading strategies.",
            "levels": features.get("support_resistance_levels") or [],
            "contextual_insights": features.get("contextual_insights") or {},
        },
        "news_and_corporate_catalysts": {
            "feed_verified": corporate_events_feed_verified,
            "verified_feeds": v_corp_feeds,
            "missing_feeds": m_corp_feeds,
            "feed_run_ids": corp_run_ids,
            "clearance_status": corporate_clearance_status,
            "events": evts,
            "event_blackout_active": (not event_safe) if corporate_events_feed_verified else None,
            "blackout_details": blackout_events,
            "source_policy": "Official NSE/BSE exchange filings take priority; zero fabricated catalysts. Missing feeds never imply safety.",
        },
        "fno_and_institutional_context": {
            "fno_applicable": fno_applicable,
            "conventional_interpretation": fno_buildup,
            "futures_close": float(deriv["futures_close"]) if deriv.get("futures_close") is not None else None,
            "futures_oi": deriv.get("futures_oi"),
            "oi_change": deriv.get("oi_change"),
            "futures_basis_pct": deriv.get("futures_basis_pct"),
            "fno_ban_flag": bool(deriv.get("ban_flag")),
            "fno_ban_cash_note": "F&O ban is a derivatives-segment MWPL restriction and does NOT automatically prohibit cash-equity buying.",
            "option_oi": deriv.get("option_oi") or {},
            "bulk_block_deals": stock_deals,
            "deals_feed_verified": deals_feed_verified,
            "fii_context_disclaimer": "Participant FII derivatives stats are market-wide context only, NEVER stock-specific ownership evidence.",
        },
        "surveillance_status": surv or {"status": "UNAVAILABLE"},
        "risk_plan_and_entry": (
            trade_plan_preview if state in {"ENTRY_READY", "TRADE_CANDIDATE"} else (
                {
                    "plan_created": False,
                    "provisional_preview_only": True,
                    "reason": (
                        f"Technically qualified provisionally, with {len(v_corp_feeds)}/{total_corp_feeds} corporate feeds COMPLETE "
                        f"({', '.join(v_corp_feeds)}) and only {', '.join(m_corp_feeds)} NOT_CONFIGURED (ELIG-009). "
                        "Conditional trade plan withheld until full dual-exchange corporate clearance is verified."
                        if (v_corp_feeds and m_corp_feeds)
                        else "Technically qualified provisionally, but mandatory corporate announcement/results feeds are NOT_CONFIGURED (ELIG-009). Conditional trade plan withheld until corporate clearance is verified."
                    ),
                    "preview_levels": trade_plan_preview,
                    "failed_rule_ids": [r.rule_id for r in failed_non_warn],
                }
                if state == "PROVISIONAL_CANDIDATE"
                else {
                    "plan_created": False,
                    "reason": decision_summary,
                    "failed_rule_ids": [r.rule_id for r in failed_non_warn],
                }
            )
        ),
        "experimental_modules": features.get("experimental_modules") or {},
    }

    return {
        "instrument_id": member.get("instrument_id"),
        "symbol": sym,
        "company_name": member["company_name"],
        "memberships": member.get("memberships") or [],
        "industry": member.get("industry"),
        "state": state,
        "score": total_score,
        "raw_score": total_score,
        "score_band": _score_band(total_score, s_cfg["bands"]),
        "primary_benchmark_id": bench_id,
        "benchmark_type": bench_type,
        "data_coverage_pct": data_coverage_pct,
        "essential_data_complete": essential_data_complete,
        "decision_summary": decision_summary,
        "score_breakdown": score_breakdown,
        "rules": [r.to_dict() for r in rules],
        "failed_rules": [r.to_dict() for r in failed_non_warn],
        "insight_report": insight_report,
    }
