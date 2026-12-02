"""Phase 4 Bulk/Block Deal Context & Surveillance/Governance Risk Analyzer (Sections 7 & 8).

Non-negotiable rules:
- Preserve exact published buyer/seller names; NEVER infer institutional identity ('FII', 'MF', 'Promoter').
- Preserve deal revisions (supersede prior current view while retaining historical version).
- Distinguish `NO_REPORTED_BULK_BLOCK_DEAL` (complete source check -> neutral) vs `DEAL_SOURCE_INCOMPLETE` (UNKNOWN).
- Never flatten exchange surveillance/restrictions into a single boolean; preserve exact type, stage, scope,
  procedural status (allegation vs interim vs final order), and 3-tier governance level (`INFO`, `REVIEW_REQUIRED`, `BLOCK_NEW_LONG`).
- F&O ban is `DERIVATIVES_ONLY` warning (`INFO`), NEVER `BLOCK_NEW_LONG` for cash equity!
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.research.config import Phase4Config
from app.research.contracts import (
    EventType,
    GovernanceFlagLevel,
    ProceduralStatus,
    RiskSeverity,
)
from app.research.models import ResearchBulkBlockDeal
from app.services.nse_swing.calendar_service import default_calendar


def ingest_bulk_block_deals(
    session: Session,
    *,
    source_code: str,
    raw_deals: list[dict[str, Any]],
    universe_by_symbol: dict[str, dict[str, Any]],
    source_checksum: str | None = None,
) -> dict[str, int]:
    """Persist exchange bulk/block deals with exact published names and revision lineage."""
    inserted = 0
    revisions = 0
    deduped = 0
    quarantined = 0

    for raw in raw_deals:
        sym = str(raw.get("symbol") or "").strip().upper()
        member = universe_by_symbol.get(sym)
        if member is None:
            continue  # Strictly ten-index universe only!
        try:
            qty = int(raw["quantity"])
            px = Decimal(str(raw["price"]))
            if qty <= 0 or px <= 0:
                raise ValueError("Non-positive deal quantity or price")
            td_raw = raw["trade_date"]
            td = td_raw if isinstance(td_raw, date) else date.fromisoformat(str(td_raw)[:10])
            client_exact = str(raw.get("client_name_exact") or raw.get("client_name") or "").strip()
            if not client_exact:
                raise ValueError("Missing published client name")
            side = str(raw.get("side") or "UNKNOWN").strip().upper()
            if side not in {"BUY", "SELL", "UNKNOWN"}:
                side = "UNKNOWN"
            ext_id = str(raw.get("deal_external_id") or f"{sym}_{td.isoformat()}_{client_exact[:24]}_{side}_{qty}")
            rev = int(raw.get("revision_number") or 1)
        except Exception:
            quarantined += 1
            continue

        existing = session.scalar(
            select(ResearchBulkBlockDeal).where(
                ResearchBulkBlockDeal.source_code == source_code,
                ResearchBulkBlockDeal.deal_external_id == ext_id,
                ResearchBulkBlockDeal.revision_number == rev,
            )
        )
        if existing is not None:
            deduped += 1
            continue

        # Supersede any prior revision of the SAME deal_external_id while retaining historical record!
        prior_rows = session.scalars(
            select(ResearchBulkBlockDeal).where(
                ResearchBulkBlockDeal.source_code == source_code,
                ResearchBulkBlockDeal.deal_external_id == ext_id,
                ResearchBulkBlockDeal.is_current.is_(True),
            )
        ).all()
        for pr in prior_rows:
            pr.is_current = False
            revisions += 1

        turnover = (px * Decimal(qty)).quantize(Decimal("0.01"))
        session.add(
            ResearchBulkBlockDeal(
                source_code=source_code,
                deal_external_id=ext_id,
                revision_number=rev,
                is_current=True,
                security_id=member["instrument_id"],
                symbol=sym,
                trade_date=td,
                deal_type=str(raw.get("deal_type") or "BULK").upper(),
                client_name_exact=client_exact,
                side=side,
                quantity=qty,
                price=px.quantize(Decimal("0.0001")),
                turnover_inr=turnover,
                remarks=raw.get("remarks"),
                source_url=raw.get("source_url"),
                source_checksum=source_checksum,
                published_at=raw.get("published_at") if isinstance(raw.get("published_at"), datetime) else datetime.now(timezone.utc),
            )
        )
        session.flush()
        inserted += 1

    session.flush()
    return {"inserted": inserted, "revisions": revisions, "deduped": deduped, "quarantined": quarantined}


def analyze_stock_deals(
    *,
    session_date: date,
    deals: list[dict[str, Any]],
    deal_source_complete: bool,
    prior_20d_median_volume: float | None,
    cfg: Phase4Config,
) -> dict[str, Any]:
    """Summarize latest 5-session (scoring) and 20-session (history) bulk/block deal activity."""
    d_cfg = cfg.catalyst_positioning_score["components"]["bulk_block_deals"]
    lookback = int(d_cfg.get("default_lookback_sessions", 5))
    hist_lookback = int(d_cfg.get("history_display_sessions", 20))

    win_5_start = default_calendar.add_trading_sessions(session_date, -(lookback - 1))
    win_20_start = default_calendar.add_trading_sessions(session_date, -(hist_lookback - 1))

    if not deal_source_complete:
        return {
            "status": "DEAL_SOURCE_INCOMPLETE",
            "deal_source_complete": False,
            "window_5d_deals": [],
            "window_20d_deals": [],
            "buy_qty_5d": 0,
            "sell_qty_5d": 0,
            "net_qty_5d": 0,
            "qty_vs_20d_median_vol_ratio": None,
            "direction_verdict": "UNKNOWN",
            "significance_verdict": "UNKNOWN",
            "reason_codes": ["DEAL_SOURCE_INCOMPLETE"],
            "disclaimer": "Official bulk/block deal feed incomplete; never assumed to mean no deals.",
        }

    # Keep only current (non-superseded) records inside windows
    current_deals = [d for d in deals if d.get("is_current", True)]
    win_5: list[dict[str, Any]] = []
    win_20: list[dict[str, Any]] = []

    for d in current_deals:
        td = d["trade_date"]
        if isinstance(td, str):
            td = date.fromisoformat(td[:10])
        if win_20_start <= td <= session_date:
            win_20.append({**d, "trade_date": td.isoformat()})
        if win_5_start <= td <= session_date:
            win_5.append({**d, "trade_date": td.isoformat()})

    if not win_5:
        return {
            "status": "NO_REPORTED_BULK_BLOCK_DEAL",
            "deal_source_complete": True,
            "window_5d_deals": [],
            "window_20d_deals": win_20,
            "buy_qty_5d": 0,
            "sell_qty_5d": 0,
            "net_qty_5d": 0,
            "qty_vs_20d_median_vol_ratio": 0.0 if prior_20d_median_volume else None,
            "direction_verdict": "NO_REPORTED_DEAL_NEUTRAL",
            "significance_verdict": "NO_REPORTED_DEAL_NEUTRAL",
            "reason_codes": ["NO_REPORTED_BULK_BLOCK_DEAL"],
            "disclaimer": "No bulk/block deals reported in complete official feed for the 5-session window (does not imply zero institutional activity).",
        }

    buy_qty = sum(int(d["quantity"]) for d in win_5 if str(d["side"]).upper() == "BUY")
    sell_qty = sum(int(d["quantity"]) for d in win_5 if str(d["side"]).upper() == "SELL")
    net_qty = buy_qty - sell_qty
    gross_qty = buy_qty + sell_qty
    vol_ratio = (
        round(gross_qty / float(prior_20d_median_volume), 4)
        if (prior_20d_median_volume is not None and prior_20d_median_volume > 0)
        else None
    )

    reasons: list[str] = []
    if net_qty > 0 and buy_qty >= sell_qty * 1.25:
        dir_v = "NET_BUY"
        reasons.append("DEAL_NET_BUY_REPORTED")
    elif net_qty < 0 and sell_qty >= buy_qty * 1.25:
        dir_v = "NET_SELL"
        reasons.append("DEAL_NET_SELL_REPORTED")
    else:
        dir_v = "MIXED"

    if vol_ratio is None:
        sig_v = "UNKNOWN_DENOMINATOR"
    elif vol_ratio >= 0.50:
        sig_v = "MATERIAL"
    elif vol_ratio >= 0.15:
        sig_v = "MODERATE"
    else:
        sig_v = "IMMATERIAL"

    return {
        "status": "AVAILABLE",
        "deal_source_complete": True,
        "window_5d_deals": win_5,
        "window_20d_deals": win_20,
        "buy_qty_5d": buy_qty,
        "sell_qty_5d": sell_qty,
        "net_qty_5d": net_qty,
        "qty_vs_20d_median_vol_ratio": vol_ratio,
        "direction_verdict": dir_v,
        "significance_verdict": sig_v,
        "reason_codes": reasons,
        "disclaimer": "Published exchange deal counterparties shown verbatim; beneficial ownership/institutional identity is NOT inferred.",
    }


def evaluate_governance_and_restrictions(
    *,
    events: list[dict[str, Any]],
    surveillance: dict[str, Any] | None,
    in_fno_ban: bool,
) -> dict[str, Any]:
    """Evaluate 3-level governance & exchange restriction flags without flattening distinct rules into 1 boolean."""
    flags: list[dict[str, Any]] = []
    reasons: list[str] = []
    has_block = False
    has_review = False

    surv = surveillance or {}
    if surv.get("suspended"):
        has_block = True
        flags.append({
            "restriction_type": "SUSPENSION",
            "stage_or_category": "SUSPENDED",
            "segment_scope": "CASH_EQUITY",
            "governance_level": GovernanceFlagLevel.BLOCK_NEW_LONG.value,
            "procedural_status": ProceduralStatus.FINAL_ORDER.value,
            "evidence_summary": "Official exchange trading suspension active.",
        })
        reasons.append("GOVERNANCE_CRITICAL_BLOCK")
    if surv.get("trade_to_trade"):
        has_block = True
        flags.append({
            "restriction_type": "T2T",
            "stage_or_category": "TRADE_TO_TRADE",
            "segment_scope": "CASH_EQUITY",
            "governance_level": GovernanceFlagLevel.BLOCK_NEW_LONG.value,
            "procedural_status": ProceduralStatus.FINAL_ORDER.value,
            "evidence_summary": "Trade-to-Trade (T2T) settlement restriction active.",
        })
        reasons.append("GOVERNANCE_CRITICAL_BLOCK")
    if surv.get("gsm_stage"):
        has_block = True
        flags.append({
            "restriction_type": "GSM",
            "stage_or_category": str(surv["gsm_stage"]),
            "segment_scope": "CASH_EQUITY",
            "governance_level": GovernanceFlagLevel.BLOCK_NEW_LONG.value,
            "procedural_status": ProceduralStatus.FINAL_ORDER.value,
            "evidence_summary": f"Graded Surveillance Measure ({surv['gsm_stage']}) active.",
        })
        reasons.append("GOVERNANCE_CRITICAL_BLOCK")
    if surv.get("periodic_call_auction"):
        has_block = True
        flags.append({
            "restriction_type": "PCA",
            "stage_or_category": "PERIODIC_CALL_AUCTION",
            "segment_scope": "CASH_EQUITY",
            "governance_level": GovernanceFlagLevel.BLOCK_NEW_LONG.value,
            "procedural_status": ProceduralStatus.FINAL_ORDER.value,
            "evidence_summary": "Periodic Call Auction restriction active.",
        })
        reasons.append("GOVERNANCE_CRITICAL_BLOCK")

    asm_stage = str(surv.get("asm_stage") or "").strip().upper().replace("_", " ")
    if asm_stage:
        severe_asm = any(s in asm_stage for s in ("STAGE II", "STAGE 2", "STAGE III", "STAGE 3", "STAGE IV", "STAGE 4"))
        if severe_asm:
            has_block = True
            lvl = GovernanceFlagLevel.BLOCK_NEW_LONG.value
            reasons.append("GOVERNANCE_CRITICAL_BLOCK")
        else:
            lvl = GovernanceFlagLevel.INFO.value
        flags.append({
            "restriction_type": "ASM",
            "stage_or_category": asm_stage,
            "segment_scope": "CASH_EQUITY",
            "governance_level": lvl,
            "procedural_status": ProceduralStatus.NOT_APPLICABLE.value,
            "evidence_summary": f"ASM surveillance stage {asm_stage} active.",
        })

    # F&O ban is strictly DERIVATIVES_ONLY INFO/warning — NEVER blocks cash equity!
    if in_fno_ban:
        flags.append({
            "restriction_type": "FNO_BAN",
            "stage_or_category": "MWPL_GT_95_PCT",
            "segment_scope": "DERIVATIVES_ONLY",
            "governance_level": GovernanceFlagLevel.INFO.value,
            "procedural_status": ProceduralStatus.NOT_APPLICABLE.value,
            "evidence_summary": "Derivatives ban period (>95% MWPL); cash-equity purchase is NOT prohibited.",
        })
        reasons.append("FNO_BAN_DERIVATIVES_ONLY")

    # Corporate governance & regulatory event flags
    for ev in events:
        if ev.get("event_status") in {"CANCELLED", "SUPERSEDED", "UNVERIFIED"}:
            continue
        et = ev.get("event_type")
        sev = ev.get("risk_severity")
        proc = ev.get("procedural_status", ProceduralStatus.NOT_APPLICABLE.value)

        if et in {
            EventType.INSOLVENCY_OR_LIQUIDATION_OR_CIRP.value,
            EventType.DEBT_DEFAULT_OR_RESTRUCTURING.value,
        } or (sev == RiskSeverity.CRITICAL.value and ev.get("direction") == "NEGATIVE"):
            has_block = True
            flags.append({
                "restriction_type": "GOVERNANCE",
                "stage_or_category": str(et),
                "segment_scope": "CASH_EQUITY",
                "governance_level": GovernanceFlagLevel.BLOCK_NEW_LONG.value,
                "procedural_status": proc,
                "evidence_summary": f"{ev.get('headline', '')} [procedural_status={proc}]",
            })
            reasons.append("GOVERNANCE_CRITICAL_BLOCK")
        elif et in {
            EventType.AUDITOR_APPOINTMENT_OR_RESIGNATION_OR_QUALIFICATION.value,
            EventType.PROMOTER_PLEDGE_OR_RELEASE.value,
            EventType.REGULATORY_INVESTIGATION_OR_ORDER.value,
            EventType.FRAUD_OR_ALLEGATION_OR_RESTATEMENT.value,
            EventType.ORDER_CANCELLATION_OR_LOSS.value,
        } and ev.get("direction") == "NEGATIVE":
            # Procedural precision: allegations & interim orders -> REVIEW_REQUIRED (never call allegation proven!)
            if et == EventType.AUDITOR_APPOINTMENT_OR_RESIGNATION_OR_QUALIFICATION.value and sev == RiskSeverity.CRITICAL.value:
                has_block = True
                lvl = GovernanceFlagLevel.BLOCK_NEW_LONG.value
                reasons.append("GOVERNANCE_CRITICAL_BLOCK")
            else:
                has_review = True
                lvl = GovernanceFlagLevel.REVIEW_REQUIRED.value
                reasons.append("GOVERNANCE_REVIEW_REQUIRED")
            flags.append({
                "restriction_type": "GOVERNANCE",
                "stage_or_category": str(et),
                "segment_scope": "CASH_EQUITY",
                "governance_level": lvl,
                "procedural_status": proc,
                "evidence_summary": f"{ev.get('headline', '')} [procedural_status={proc}]",
            })

    return {
        "flags": flags,
        "has_governance_block": has_block,
        "has_governance_review": has_review,
        "reason_codes": sorted(set(reasons)),
    }
