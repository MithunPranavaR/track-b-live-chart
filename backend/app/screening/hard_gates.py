"""Phase 3 Hard Eligibility Gates (ELIG-001 through ELIG-012) — Section 4.

Non-negotiable rules:
- Hard gates run BEFORE scoring and can NEVER be rescued by any numeric score.
- Exchange restrictions are classified by severity — never blanket-rejected:
  - GSM / Trade-to-Trade / Periodic Call Auction / Suspension / tight circuit -> BLOCKED
  - ASM Stage I -> WARN_ONLY (`RESTRICTION_ASM_WARNING`); ASM Stage II+ -> BLOCKED
  - F&O Ban -> `WARN_ONLY` (`FNO_BAN_DERIVATIVES_ONLY`) — NEVER blocks a cash-equity purchase!
- Stale/invalid quote spread -> `UNKNOWN` (never treated as 0.0% spread!).
- Liquidity >= ₹5 crore (exact Decimal comparison on `50000000` INR).
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from app.market_features.contracts import FeatureStatus, PriceBasis
from app.screening.config import Phase3Config
from app.screening.contracts import FilterStatus, ReasonRecord, ReasonSeverity, make_reason
from app.services.nse_swing.calendar_service import default_calendar


def compute_spread_pct(quote: dict[str, Any] | None, *, now_utc: datetime, max_age_seconds: int = 300) -> tuple[Decimal | None, str, str]:
    """Compute validated bid-ask spread percentage.

    Formula: `((best_ask - best_bid) / ((best_ask + best_bid) / 2)) * 100`.
    Returns `(spread_pct, status, note)` where status in `AVAILABLE | STALE | INVALID | MISSING`.
    """
    if not quote:
        return None, "MISSING", "No bid/ask quote snapshot available."
    ts = quote.get("observed_at")
    if isinstance(ts, str):
        try:
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            return None, "INVALID", "Malformed quote timestamp."
    if isinstance(ts, datetime):
        ts_utc = ts.astimezone(timezone.utc) if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
        age = (now_utc - ts_utc).total_seconds()
        if age > max_age_seconds or age < -60:
            return None, "STALE", f"Quote age {int(age)}s exceeds freshness limit ({max_age_seconds}s)."
    else:
        return None, "INVALID", "Quote timestamp missing."

    try:
        bid = Decimal(str(quote["best_bid"]))
        ask = Decimal(str(quote["best_ask"]))
    except (KeyError, TypeError, ValueError, Exception):
        return None, "INVALID", "Non-numeric bid/ask quote values."

    if bid <= 0 or ask <= 0 or ask < bid:
        return None, "INVALID", f"Invalid/crossed quote: bid={bid}, ask={ask}."

    mid = (ask + bid) / Decimal("2")
    pct = ((ask - bid) / mid) * Decimal("100")
    return pct.quantize(Decimal("0.0001")), "AVAILABLE", "Fresh validated bid-ask quote."


def evaluate_hard_gates(
    *,
    member: dict[str, Any],
    feature_snap: dict[str, Any] | None,
    scan_session: date,
    cfg: Phase3Config,
    surveillance: dict[str, Any] | None = None,
    derivatives: dict[str, Any] | None = None,
    corporate_events: list[dict[str, Any]] | None = None,
    quote: dict[str, Any] | None = None,
    phase4_clearance: dict[str, Any] | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate all 12 ELIG-* hard gates independently and return structured gate outcomes + reasons."""
    hg = cfg.hard_gates
    fr = cfg.freshness
    as_of = scan_session.isoformat()
    snap_id = feature_snap.get("snapshot_id") if feature_snap else None
    ref_now = now_utc or datetime.now(timezone.utc)

    gates: dict[str, dict[str, Any]] = {}
    reasons: list[ReasonRecord] = []

    def _rec_gate(
        rule_id: str,
        status: str,
        observed: Any,
        threshold: Any,
        unit: str,
        outcome_hint: str | None,
        msg: str,
    ) -> None:
        gates[rule_id] = {
            "rule_id": rule_id,
            "status": status,
            "observed_value": observed,
            "threshold": threshold,
            "unit": unit,
            "failure_outcome": outcome_hint if status != FilterStatus.PASS.value else None,
            "message": msg,
        }

    # --- ELIG-001: Index-universe membership ---
    memberships = list(member.get("memberships") or [])
    allowed_set = set(cfg.universe["index_codes"])
    valid_memberships = [m for m in memberships if m in allowed_set]
    if valid_memberships:
        _rec_gate("ELIG-001", FilterStatus.PASS.value, valid_memberships, ">=1 configured index", "indices", None, f"Member of {', '.join(valid_memberships)}.")
    else:
        _rec_gate("ELIG-001", FilterStatus.FAIL.value, memberships, ">=1 configured index", "indices", "NOT_IN_UNIVERSE", "Security is not in the point-in-time ten-index union.")
        reasons.append(make_reason(
            "UNIVERSE_NOT_MEMBER",
            message="Security is not a constituent of any of the ten configured Nifty indices on the scan session.",
            observed_value=memberships,
            observed_unit="index_codes",
            threshold_operator="intersects",
            threshold_value=list(cfg.universe["index_codes"]),
            source_feature="index_memberships",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider only if admitted to one of the ten configured Nifty indices.",
        ))

    # --- ELIG-002: Security type / series ---
    sec_type = str(member.get("security_type") or "EQUITY").upper()
    series = str(member.get("series") or "UNKNOWN").upper()
    allowed_series = {str(s).upper() for s in hg.get("allowed_series", ["EQ"])}
    is_sme = series in {"SM", "ST"} or "SME" in sec_type
    sec_type_ok = ("EQUITY" in sec_type or sec_type == "EQ") and not is_sme
    series_ok = series in allowed_series

    if sec_type_ok and series_ok:
        _rec_gate("ELIG-002", FilterStatus.PASS.value, f"{sec_type}/{series}", f"EQUITY/{sorted(allowed_series)}", "series", None, f"Permitted NSE mainboard cash equity ({series}).")
    else:
        _rec_gate("ELIG-002", FilterStatus.FAIL.value, f"{sec_type}/{series}", f"EQUITY/{sorted(allowed_series)}", "series", "BLOCKED", f"Disallowed security type/series: {sec_type}/{series}.")
        code = "SECURITY_TYPE_NOT_ALLOWED" if not sec_type_ok else "SECURITY_SERIES_NOT_ALLOWED"
        reasons.append(make_reason(
            code,
            message=f"Security type/series '{sec_type}/{series}' is not permitted for mainboard cash-equity swing screening (allowed series: {sorted(allowed_series)}).",
            observed_value={"security_type": sec_type, "series": series},
            observed_unit="nse_series",
            threshold_operator="in",
            threshold_value=sorted(allowed_series),
            source_feature="security_series",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider only if traded in permitted NSE mainboard EQ series.",
        ))

    # --- ELIG-003: Historical data depth (>= 200 completed daily sessions) ---
    min_hist = int(hg.get("min_history_sessions", 200))
    hist_n = int((feature_snap or {}).get("history_sessions") or 0)
    if feature_snap is None:
        _rec_gate("ELIG-003", FilterStatus.UNKNOWN.value, 0, min_hist, "sessions", "DATA_INCOMPLETE", "No Phase 2 feature snapshot available.")
        reasons.append(make_reason(
            "DATA_CANDLE_MISSING",
            message="No Phase 2 daily feature snapshot exists for this security on the scan session.",
            observed_value=None,
            observed_unit="snapshot",
            threshold_operator="exists",
            threshold_value=as_of,
            source_feature="stock_daily_feature_snapshot",
            source_snapshot_id=None,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Re-run Phase 2 feature computation after Phase 1 data ingestion completes.",
        ))
    elif hist_n >= min_hist:
        _rec_gate("ELIG-003", FilterStatus.PASS.value, hist_n, min_hist, "sessions", None, f"{hist_n} completed daily sessions available (>= {min_hist}).")
    else:
        _rec_gate("ELIG-003", FilterStatus.UNKNOWN.value, hist_n, min_hist, "sessions", "DATA_INCOMPLETE", f"Only {hist_n} completed daily sessions available (minimum {min_hist} required).")
        reasons.append(make_reason(
            "DATA_INSUFFICIENT_HISTORY",
            message=f"Only {hist_n} completed daily trading sessions available, below the {min_hist}-session screening minimum.",
            observed_value=hist_n,
            observed_unit="sessions",
            threshold_operator=">=",
            threshold_value=min_hist,
            source_feature="history_sessions",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when=f"Reconsider once at least {min_hist} completed trading sessions are ingested.",
        ))

    # --- ELIG-007: Data freshness & session alignment ---
    snap_date = (feature_snap or {}).get("as_of_session")
    field_statuses = (feature_snap or {}).get("field_statuses") or {}
    price_st = field_statuses.get("price_series")
    if feature_snap is None:
        _rec_gate("ELIG-007", FilterStatus.UNKNOWN.value, None, as_of, "session_date", "DATA_INCOMPLETE", "Essential daily feature snapshot missing.")
    elif price_st == FeatureStatus.SOURCE_NOT_FINAL.value:
        _rec_gate("ELIG-007", FilterStatus.UNKNOWN.value, "NOT_FINAL", "FINAL", "finality", "DATA_INCOMPLETE", "Daily OHLCV bar is provisional / not final.")
        reasons.append(make_reason(
            "DATA_CANDLE_NOT_FINAL",
            message=f"Daily price bar for {as_of} is provisional/not final; excluded from finalized EOD screening.",
            observed_value="SOURCE_NOT_FINAL",
            observed_unit="finality",
            threshold_operator="==",
            threshold_value="FINAL",
            source_feature="price_series",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Re-run after finalized EOD OHLCV bars are ingested.",
        ))
    elif price_st == FeatureStatus.SOURCE_STALE.value or snap_date != as_of:
        _rec_gate("ELIG-007", FilterStatus.UNKNOWN.value, snap_date or "STALE", as_of, "session_date", "DATA_INCOMPLETE", f"Daily candle stale (as_of={snap_date}, expected={as_of}).")
        reasons.append(make_reason(
            "DATA_CANDLE_STALE",
            message=f"Latest valid daily bar is stale relative to scan session {as_of}.",
            observed_value=snap_date,
            observed_unit="session_date",
            threshold_operator="==",
            threshold_value=as_of,
            source_feature="price_series",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when=f"Re-run after EOD data for {as_of} is published and ingested.",
        ))
    elif price_st == FeatureStatus.SOURCE_MISSING.value:
        _rec_gate("ELIG-007", FilterStatus.UNKNOWN.value, "MISSING", as_of, "session_date", "DATA_INCOMPLETE", "Daily price bar missing.")
        reasons.append(make_reason(
            "DATA_CANDLE_MISSING",
            message=f"Daily price bar missing for {as_of}.",
            observed_value="SOURCE_MISSING",
            observed_unit="status",
            threshold_operator="==",
            threshold_value="AVAILABLE",
            source_feature="price_series",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when=f"Re-run after EOD daily candle for {as_of} is ingested.",
        ))
    else:
        _rec_gate("ELIG-007", FilterStatus.PASS.value, snap_date, as_of, "session_date", None, "Daily feature snapshot is final and aligned to scan session.")

    # --- ELIG-008: Corporate-action integrity ---
    price_basis = (feature_snap or {}).get("price_basis", PriceBasis.RAW_UNADJUSTED.value)
    if price_basis == PriceBasis.ACTION_ADJUSTMENT_UNVERIFIED.value or price_st == FeatureStatus.ACTION_ADJUSTMENT_UNVERIFIED.value:
        _rec_gate("ELIG-008", FilterStatus.UNKNOWN.value, price_basis, "VERIFIED_BASIS", "price_basis", "DATA_INCOMPLETE", "Unresolved corporate-action adjustment basis.")
        reasons.append(make_reason(
            "DATA_CORPORATE_ACTION_UNVERIFIED",
            message="Corporate-action adjustment basis is unverified or mixed; returns and breakout references cannot be trusted.",
            observed_value=price_basis,
            observed_unit="price_basis",
            threshold_operator="!=",
            threshold_value="ACTION_ADJUSTMENT_UNVERIFIED",
            source_feature="price_basis",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Re-run Phase 2 after corporate-action adjustment factor is reconciled.",
        ))
    else:
        _rec_gate("ELIG-008", FilterStatus.PASS.value, price_basis, "CONSISTENT_BASIS", "price_basis", None, f"Price basis consistent ({price_basis}).")

    # --- ELIG-011: Price integrity ---
    adj_close = (feature_snap or {}).get("adjusted_close")
    tick_sz = (feature_snap or {}).get("tick_size")
    if feature_snap is None or adj_close is None or Decimal(str(adj_close)) <= 0 or price_st == FeatureStatus.INVALID_INPUT.value:
        _rec_gate("ELIG-011", FilterStatus.UNKNOWN.value, adj_close, "> 0", "INR", "DATA_INCOMPLETE", "Invalid or missing OHLC price record.")
        if not any(r.reason_code in {"DATA_CANDLE_MISSING", "DATA_CANDLE_STALE", "DATA_CANDLE_NOT_FINAL", "DATA_CORPORATE_ACTION_UNVERIFIED"} for r in reasons):
            reasons.append(make_reason(
                "DATA_CANDLE_MISSING",
                message="Positive validated OHLC price record unavailable for scan session.",
                observed_value=adj_close,
                observed_unit="INR",
                threshold_operator=">",
                threshold_value=0,
                source_feature="adjusted_close",
                source_snapshot_id=snap_id,
                as_of_session=as_of,
                blocking=True,
                method_version=cfg.version,
                reconsider_when="Re-run after valid OHLC bar is ingested.",
            ))
    else:
        _rec_gate("ELIG-011", FilterStatus.PASS.value, float(adj_close), "> 0", "INR", None, f"Valid positive close ₹{float(adj_close):.2f} (tick={tick_sz or 0.05}).")

    # --- ELIG-004: Liquidity (20D median traded value >= ₹5 crore) ---
    min_tv = Decimal(str(hg.get("min_median_traded_value_20d_inr", 50_000_000)))
    raw_med_tv = (feature_snap or {}).get("median_traded_value_20d_inr")
    if raw_med_tv is None:
        _rec_gate("ELIG-004", FilterStatus.UNKNOWN.value, None, float(min_tv), "INR", "DATA_INCOMPLETE", "20D median traded value unavailable.")
    else:
        med_tv = Decimal(str(raw_med_tv))
        if med_tv >= min_tv:
            _rec_gate("ELIG-004", FilterStatus.PASS.value, float(med_tv), float(min_tv), "INR", None, f"20D median traded value ₹{float(med_tv)/1e7:.2f} Cr >= ₹{float(min_tv)/1e7:.2f} Cr.")
        else:
            _rec_gate("ELIG-004", FilterStatus.FAIL.value, float(med_tv), float(min_tv), "INR", "REJECTED", f"20D median traded value ₹{float(med_tv)/1e7:.2f} Cr < ₹{float(min_tv)/1e7:.2f} Cr.")
            reasons.append(make_reason(
                "LIQUIDITY_MEDIAN_TURNOVER_BELOW_MIN",
                message=f"20-session median traded value is ₹{float(med_tv)/1e7:.2f} crore, below the ₹{float(min_tv)/1e7:.2f} crore minimum.",
                observed_value=float(med_tv),
                observed_unit="INR",
                threshold_operator=">=",
                threshold_value=float(min_tv),
                source_feature="median_traded_value_20d_inr",
                source_snapshot_id=snap_id,
                as_of_session=as_of,
                blocking=True,
                method_version=cfg.version,
                reconsider_when=f"Reconsider when 20-session median traded value reaches at least ₹{float(min_tv)/1e7:.2f} crore.",
            ))

    # --- ELIG-005: Trading status (not suspended/delisted) ---
    surv = surveillance or {}
    inst_st = str(member.get("instrument_status") or "ACTIVE").upper()
    is_suspended = bool(surv.get("suspended")) or inst_st == "SUSPENDED"
    is_delisted = inst_st == "DELISTED"
    if is_suspended or is_delisted:
        code = "SECURITY_DELISTED" if is_delisted else "SECURITY_SUSPENDED"
        _rec_gate("ELIG-005", FilterStatus.FAIL.value, "DELISTED" if is_delisted else "SUSPENDED", "ACTIVE", "status", "BLOCKED", f"Security status is {code}.")
        reasons.append(make_reason(
            code,
            message="Security is currently suspended or delisted from normal NSE trading.",
            observed_value=inst_st if is_delisted else "SUSPENDED",
            observed_unit="trading_status",
            threshold_operator="==",
            threshold_value="ACTIVE",
            source_feature="surveillance_status",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider only if normal exchange trading resumes.",
        ))
    else:
        _rec_gate("ELIG-005", FilterStatus.PASS.value, "ACTIVE", "ACTIVE", "status", None, "Security active for normal NSE cash trading.")

    # --- ELIG-006: Exchange restrictions (classified by severity; F&O ban is WARN_ONLY for cash!) ---
    block_restrictions: list[tuple[str, str]] = []
    warn_restrictions: list[tuple[str, str]] = []

    if surv.get("gsm_stage"):
        block_restrictions.append(("RESTRICTION_GSM_BLOCK", f"GSM surveillance stage '{surv['gsm_stage']}' active."))
    if surv.get("trade_to_trade"):
        block_restrictions.append(("RESTRICTION_TRADE_TO_TRADE", "Security is in Trade-to-Trade (T2T) settlement restriction."))
    if surv.get("periodic_call_auction"):
        block_restrictions.append(("RESTRICTION_PERIODIC_CALL_AUCTION", "Security is restricted to Periodic Call Auction."))
    if surv.get("esm_flag"):
        block_restrictions.append(("EXIT_FEASIBILITY_UNACCEPTABLE", "Enhanced Surveillance Measure (ESM) active."))

    asm_stage = str(surv.get("asm_stage") or "").strip().upper().replace("_", " ")
    if asm_stage:
        if any(s in asm_stage for s in ("STAGE II", "STAGE 2", "STAGE III", "STAGE 3", "STAGE IV", "STAGE 4")):
            block_restrictions.append(("EXIT_FEASIBILITY_UNACCEPTABLE", f"Severe ASM restriction ({asm_stage}) active."))
        else:
            # Stage I / Long-term Stage 1 ASM: WARNING only — NOT blanket-rejected!
            warn_restrictions.append(("RESTRICTION_ASM_WARNING", f"ASM surveillance ({asm_stage}) active — review margin/liquidity terms."))

    # F&O ban: WARN_ONLY for cash equity — NEVER blocks cash equity purchase (Section 4.1)!
    deriv = derivatives or {}
    if deriv.get("ban_flag"):
        warn_restrictions.append((
            "FNO_BAN_DERIVATIVES_ONLY",
            "Security is in NSE F&O MWPL ban list (derivatives restriction only; cash-equity purchase is NOT blocked).",
        ))

    for rcode, rmsg in warn_restrictions:
        reasons.append(make_reason(
            rcode,
            message=rmsg,
            observed_value=asm_stage if "ASM" in rcode else True,
            observed_unit="restriction_flag",
            threshold_operator="review",
            threshold_value="WARN_ONLY",
            source_feature="surveillance_or_derivatives",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=False,
            severity=ReasonSeverity.WARN.value,
            method_version=cfg.version,
        ))

    if block_restrictions:
        _rec_gate("ELIG-006", FilterStatus.FAIL.value, [c for c, _ in block_restrictions], "NO_BLOCKING_RESTRICTION", "surveillance", "BLOCKED", "; ".join(m for _, m in block_restrictions))
        for rcode, rmsg in block_restrictions:
            reasons.append(make_reason(
                rcode,
                message=rmsg,
                observed_value=surv,
                observed_unit="exchange_restriction",
                threshold_operator="==",
                threshold_value="NONE",
                source_feature="surveillance_daily",
                source_snapshot_id=snap_id,
                as_of_session=as_of,
                blocking=True,
                severity=ReasonSeverity.BLOCK.value,
                method_version=cfg.version,
                reconsider_when="Reconsider after NSE removes the blocking surveillance/settlement restriction.",
            ))
    else:
        _rec_gate("ELIG-006", FilterStatus.PASS.value, "CLEAR" if not warn_restrictions else "WARNINGS_ONLY", "NO_BLOCKING_RESTRICTION", "surveillance", None, "No blocking exchange surveillance restriction.")

    # --- ELIG-012: Circuit / exit feasibility ---
    band_pct = surv.get("band_pct")
    repeated_circuits = int(surv.get("recent_circuit_lock_days") or 0)
    if (band_pct is not None and float(band_pct) <= 2.0) or repeated_circuits >= 2:
        code = "REPEATED_CIRCUIT_RISK" if repeated_circuits >= 2 else "RESTRICTION_PRICE_BAND_RISK"
        msg = (
            f"Security recorded {repeated_circuits} recent circuit-lock sessions impairing exit feasibility."
            if repeated_circuits >= 2
            else f"Tight {band_pct}% daily price band impairs orderly exit feasibility."
        )
        _rec_gate("ELIG-012", FilterStatus.FAIL.value, {"band_pct": band_pct, "circuit_days": repeated_circuits}, "band > 2% and circuits < 2", "circuit_risk", "BLOCKED", msg)
        reasons.append(make_reason(
            code,
            message=msg,
            observed_value={"band_pct": band_pct, "recent_circuit_lock_days": repeated_circuits},
            observed_unit="circuit_band",
            threshold_operator=">",
            threshold_value=2.0,
            source_feature="surveillance_band",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider when price band widens and repeated circuit locks subside.",
        ))
    else:
        _rec_gate("ELIG-012", FilterStatus.PASS.value, band_pct, "> 2%", "percent", None, "No circuit-lock exit feasibility block detected.")

    # --- ELIG-009: Scheduled event risk (results blackout -1/+1 sessions; Phase 4 clearance boundary) ---
    blk_before = int(hg.get("results_blackout_sessions_before", 1))
    blk_after = int(hg.get("results_blackout_sessions_after", 1))
    evts = corporate_events or []
    blackout_hits: list[str] = []
    for ev in evts:
        etype = str(ev.get("event_type") or "").upper()
        if etype not in {"RESULTS", "QUARTERLY_RESULTS", "BOARD_MEETING_RESULTS"}:
            continue
        ed = ev.get("event_date")
        if isinstance(ed, str):
            try:
                ed = date.fromisoformat(ed[:10])
            except ValueError:
                ed = None
        if isinstance(ed, date):
            w_start = default_calendar.add_trading_sessions(scan_session, -blk_after)
            w_end = default_calendar.add_trading_sessions(scan_session, blk_before)
            if w_start <= ed <= w_end:
                blackout_hits.append(f"Scheduled results on {ed.isoformat()}")

    if blackout_hits:
        _rec_gate("ELIG-009", FilterStatus.FAIL.value, blackout_hits, f"outside [-{blk_before},+{blk_after}] sessions", "sessions", "BLOCKED", "; ".join(blackout_hits))
        reasons.append(make_reason(
            "EVENT_RESULTS_BLACKOUT",
            message=f"New entry blocked by scheduled results blackout ({'; '.join(blackout_hits)} within -{blk_before}/+{blk_after} sessions).",
            observed_value=blackout_hits,
            observed_unit="event_window",
            threshold_operator="outside",
            threshold_value=f"[-{blk_before},+{blk_after}]",
            source_feature="corporate_events",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=True,
            method_version=cfg.version,
            reconsider_when="Reconsider at least one trading session after quarterly results publication.",
        ))
    elif phase4_clearance is None:
        # Phase 4 has not yet supplied verified event-calendar clearance -> explicitly CLEARANCE_PENDING (not fake clean!)
        _rec_gate("ELIG-009", FilterStatus.PASS.value, "CLEARANCE_PENDING_PHASE_4", "NO_RESULTS_BLACKOUT", "event_window", None, "No known results blackout; full event clearance awaits Phase 4.")
        reasons.append(make_reason(
            "EVENT_CLEARANCE_PENDING",
            message="No results blackout detected in current records; full official corporate-event and news clearance awaits Phase 4.",
            observed_value="PENDING_PHASE_4",
            observed_unit="clearance",
            threshold_operator="==",
            threshold_value="PHASE_4_CLEARED",
            source_feature="phase4_event_clearance",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=False,
            severity=ReasonSeverity.INFO.value,
            method_version=cfg.version,
        ))
    else:
        clr_state = str(phase4_clearance.get("clearance_state") or "")
        if phase4_clearance.get("negative_event_block") or clr_state == "BLOCKED_NEW_LONG":
            b_reason = str(phase4_clearance.get("block_reason") or "PHASE4_BLOCKED_NEW_LONG")
            r_code = "EVENT_RESULTS_BLACKOUT" if b_reason == "EVENT_RESULTS_WITHIN_HOLDING_WINDOW" else "PHASE4_CATALYST_OR_GOVERNANCE_BLOCK"
            _rec_gate("ELIG-009", FilterStatus.FAIL.value, b_reason, "NO_NEGATIVE_CATALYST_BLOCK", "event", "BLOCKED", b_reason)
            reasons.append(make_reason(
                r_code,
                message=f"Blocked by Phase 4 clearance ({b_reason}). High score never overrides a critical event/governance block.",
                observed_value=b_reason,
                observed_unit="catalyst",
                threshold_operator="==",
                threshold_value="CLEAR",
                source_feature="phase4_event_clearance",
                source_snapshot_id=snap_id,
                as_of_session=as_of,
                blocking=True,
                method_version=cfg.version,
                reconsider_when="Reconsider after the blocking event resolves or passes outside the 5-session holding window.",
            ))
        elif phase4_clearance.get("review_required") or clr_state == "REVIEW_REQUIRED":
            _rec_gate("ELIG-009", FilterStatus.FAIL.value, "REVIEW_REQUIRED", "CLEAR", "event", "BLOCKED", "Phase 4 requires manual review before entry.")
            reasons.append(make_reason(
                "PHASE4_REVIEW_REQUIRED",
                message="Phase 4 flagged an unresolved, tentative, or interim risk item requiring authorized human review before entry.",
                observed_value="REVIEW_REQUIRED",
                observed_unit="clearance",
                threshold_operator="==",
                threshold_value="CLEAR",
                source_feature="phase4_event_clearance",
                source_snapshot_id=snap_id,
                as_of_session=as_of,
                blocking=True,
                method_version=cfg.version,
                reconsider_when="Reconsider after an authorized reviewer resolves the flagged Phase 4 event or calendar uncertainty.",
            ))
        elif phase4_clearance.get("data_incomplete") or clr_state == "DATA_INCOMPLETE":
            _rec_gate("ELIG-009", FilterStatus.UNKNOWN.value, "DATA_INCOMPLETE", "CLEAR", "event", "DATA_INCOMPLETE", "Phase 4 source data incomplete.")
            reasons.append(make_reason(
                "PHASE4_DATA_INCOMPLETE",
                message="Required Phase 4 authoritative source data (announcements, calendar, F&O, or deals) is incomplete; final clearance deferred.",
                observed_value="DATA_INCOMPLETE",
                observed_unit="clearance",
                threshold_operator="==",
                threshold_value="CLEAR",
                source_feature="phase4_event_clearance",
                source_snapshot_id=snap_id,
                as_of_session=as_of,
                blocking=True,
                severity=ReasonSeverity.UNKNOWN.value,
                method_version=cfg.version,
                reconsider_when="Re-run Phase 4 once missing or stale official feeds recover.",
            ))
        else:
            _rec_gate("ELIG-009", FilterStatus.PASS.value, clr_state or "PHASE_4_CLEARED", "NO_EVENT_BLACKOUT", "event", None, f"Event calendar & catalyst cleared by Phase 4 ({clr_state or 'CLEARED'}).")

    # --- ELIG-010: Spread / execution quality (stale quote is UNKNOWN, NEVER 0.0%!) ---
    max_spread = Decimal(str(hg.get("max_spread_pct", 0.20)))
    max_age = int(fr.get("quote_max_age_seconds", 300))
    spread_pct, spread_status, spread_note = compute_spread_pct(quote, now_utc=ref_now, max_age_seconds=max_age)

    if spread_status == "AVAILABLE" and spread_pct is not None:
        if spread_pct <= max_spread:
            _rec_gate("ELIG-010", FilterStatus.PASS.value, float(spread_pct), float(max_spread), "percent", None, f"Bid-ask spread {float(spread_pct):.4f}% <= {float(max_spread):.2f}%.")
        else:
            _rec_gate("ELIG-010", FilterStatus.FAIL.value, float(spread_pct), float(max_spread), "percent", "BLOCKED", f"Bid-ask spread {float(spread_pct):.4f}% exceeds {float(max_spread):.2f}% max.")
            reasons.append(make_reason(
                "SPREAD_ABOVE_MAX",
                message=f"Observed bid-ask spread {float(spread_pct):.4f}% exceeds configured maximum of {float(max_spread):.2f}%.",
                observed_value=float(spread_pct),
                observed_unit="percent",
                threshold_operator="<=",
                threshold_value=float(max_spread),
                source_feature="quote_spread_pct",
                source_snapshot_id=snap_id,
                as_of_session=as_of,
                blocking=True,
                method_version=cfg.version,
                reconsider_when=f"Reconsider when live bid-ask spread narrows to <= {float(max_spread):.2f}%.",
            ))
    else:
        # Stale, invalid, or missing quote -> UNKNOWN (never treated as 0% spread!)
        _rec_gate("ELIG-010", FilterStatus.UNKNOWN.value, spread_status, float(max_spread), "percent", "DATA_INCOMPLETE" if spread_status in {"STALE", "INVALID"} else None, spread_note)
        reasons.append(make_reason(
            "QUOTE_STALE_OR_INVALID",
            message=f"Bid-ask spread unknown ({spread_status}): {spread_note} Zero spread points awarded (never assumed 0%).",
            observed_value=spread_status,
            observed_unit="quote_status",
            threshold_operator="==",
            threshold_value="AVAILABLE",
            source_feature="quote_spread_pct",
            source_snapshot_id=snap_id,
            as_of_session=as_of,
            blocking=spread_status in {"STALE", "INVALID"},
            severity=ReasonSeverity.UNKNOWN.value,
            method_version=cfg.version,
            reconsider_when="Re-run with a fresh valid best bid/ask quote snapshot.",
        ))

    any_not_in_universe = gates["ELIG-001"]["status"] == FilterStatus.FAIL.value
    any_blocked = any(
        g["status"] == FilterStatus.FAIL.value and g["failure_outcome"] == "BLOCKED"
        for g in gates.values()
    )
    any_hard_rejected = any(
        g["status"] == FilterStatus.FAIL.value and g["failure_outcome"] == "REJECTED"
        for g in gates.values()
    )
    essential_incomplete = any(
        gates[gid]["status"] == FilterStatus.UNKNOWN.value
        for gid in ("ELIG-003", "ELIG-007", "ELIG-008", "ELIG-009", "ELIG-011")
    )

    return {
        "gates": gates,
        "reasons": reasons,
        "spread_pct": spread_pct,
        "spread_status": spread_status,
        "not_in_universe": any_not_in_universe,
        "blocked": any_blocked,
        "hard_rejected": any_hard_rejected,
        "essential_incomplete": essential_incomplete,
        "all_hard_gates_passed": not (any_not_in_universe or any_blocked or any_hard_rejected or essential_incomplete),
    }
