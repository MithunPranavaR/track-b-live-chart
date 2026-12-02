"""Phase 4 Corporate Announcements, News Deduplication, Taxonomy Classification & Safe AI Validation (Sections 3 & 4).

Non-negotiable safeguards:
- Preserve exact distinct timestamps (occurred / submitted / received / broadcast / published / updated / ingested).
- Deduplicate exact exchange IDs, attachment hashes, and cross-exchange reposts into ONE canonical event cluster
  while retaining EVERY source item as corroborating evidence!
- Amended/corrected/cancelled announcements create versioned revisions — NEVER destructive overwrites.
- Distinguish allegation / show-cause / investigation / interim order / final order precisely.
- Treat ALL external text/PDFs as untrusted data: detect & neutralize prompt-injection attempts.
- Optional AI proposals MUST pass strict JSON schema + mandatory evidence-pointer validation and can NEVER
  directly write scores, override hard blocks, or execute tools!
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.research.config import Phase4Config
from app.research.contracts import (
    EventDirection,
    EventNovelty,
    EventStatus,
    EventType,
    ImpactHorizon,
    Materiality,
    ProceduralStatus,
    ReviewStatus,
    RiskSeverity,
    SourceTier,
)
from app.research.models import (
    ResearchEventCluster,
    ResearchEventEvidence,
    ResearchEventRevision,
    ResearchSourceItem,
)
from app.research.sources import compute_content_hash, redact_secrets

PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)ignore\s+(all\s+)?previous\s+instructions"),
    re.compile(r"(?i)override\s+(system|safety|hard\s*block|risk|score)"),
    re.compile(r"(?i)(set|assign|give)\s+(this\s+stock\s+)?(score|points?)\s*(to|=)\s*\d+"),
    re.compile(r"(?i)(call|invoke|execute)\s+(tool|order|broker|buy|api)"),
    re.compile(r"(?i)reveal\s+(api\s*key|secret|token|system\s*prompt|credentials)"),
    re.compile(r"(?i)mark\s+(safe|cleared|buy|trade_candidate)\s+immediately"),
)


def detect_prompt_injection(text: str | None) -> list[str]:
    """Detect prompt-injection patterns embedded in untrusted filings, HTML, or PDF text."""
    if not text:
        return []
    hits: list[str] = []
    for pat in PROMPT_INJECTION_PATTERNS:
        m = pat.search(text)
        if m:
            hits.append(m.group(0))
    return hits


def sanitize_untrusted_text(text: str | None) -> tuple[str, list[str]]:
    """Neutralize prompt-injection directives in untrusted text while keeping factual content intact."""
    if not text:
        return "", []
    hits = detect_prompt_injection(text)
    cleaned = redact_secrets(text)
    for pat in PROMPT_INJECTION_PATTERNS:
        cleaned = pat.sub("[INJECTION_NEUTRALIZED]", cleaned)
    return cleaned.strip(), hits


def resolve_security_entity(
    item: dict[str, Any],
    *,
    universe_by_symbol: dict[str, dict[str, Any]],
    universe_by_isin: dict[str, dict[str, Any]],
    alias_to_symbol: dict[str, str] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Resolve entity strictly within the locked 10-index universe via ISIN -> NSE symbol -> verified alias.

    Ambiguous issuer names go to `NEEDS_REVIEW`; non-universe stocks return `(None, 'OUT_OF_UNIVERSE')`.
    """
    isin = str(item.get("isin") or "").strip().upper()
    sym = str(item.get("symbol") or "").strip().upper()
    bse_code = str(item.get("bse_scrip_code") or "").strip()

    if isin and isin in universe_by_isin:
        matched = universe_by_isin[isin]
        if sym and sym != matched["symbol"] and sym in universe_by_symbol:
            # Symbol-to-ISIN conflict! Quarantine for review!
            return None, "NEEDS_REVIEW"
        return matched, "RESOLVED"

    if sym and sym in universe_by_symbol:
        return universe_by_symbol[sym], "RESOLVED"

    if alias_to_symbol:
        for cand_key in (sym, bse_code, str(item.get("issuer_name") or "").strip().upper()):
            if cand_key and cand_key in alias_to_symbol:
                mapped_sym = alias_to_symbol[cand_key]
                if mapped_sym in universe_by_symbol:
                    return universe_by_symbol[mapped_sym], "RESOLVED"

    if item.get("ambiguous_issuer"):
        return None, "NEEDS_REVIEW"

    return None, "OUT_OF_UNIVERSE"


def classify_procedural_status(text: str) -> str:
    """Strictly distinguish allegation vs show-cause vs investigation vs interim vs final order (Section 3.4 & 8.3)."""
    low = text.lower()
    if any(k in low for k in ("final order", "penalty imposed", "convicted", "debarred by final order")):
        return ProceduralStatus.FINAL_ORDER.value
    if any(k in low for k in ("interim order", "ex-parte interim", "interim ex-parte", "ad-interim")) or ("interim" in low and "order" in low):
        return ProceduralStatus.INTERIM_ORDER.value
    if "appeal" in low or "sat stay" in low:
        return ProceduralStatus.APPEAL.value
    if "show cause" in low or "show-cause" in low or "scn" in low:
        return ProceduralStatus.SHOW_CAUSE_NOTICE.value
    if any(k in low for k in ("investigation", "probe", "inquiry", "inspection by sebi", "search and seizure")):
        return ProceduralStatus.INVESTIGATION.value
    if any(k in low for k in ("allegation", "alleged", "whistleblower", "media report claims", "unverified claim")):
        return ProceduralStatus.ALLEGATION.value
    return ProceduralStatus.NOT_APPLICABLE.value


def classify_event_deterministically(
    *,
    title: str,
    body: str,
    raw_category: str | None,
    source_tier: str,
    explicit_event_type: str | None = None,
    explicit_direction: str | None = None,
    explicit_materiality: str | None = None,
    explicit_horizon: str | None = None,
) -> dict[str, Any]:
    """Deterministic taxonomy & impact rule engine (works with LLM completely disabled!)."""
    combined = f"{title} {body} {raw_category or ''}".lower()
    proc_status = classify_procedural_status(combined)

    # Unverified social/rumour tier C -> NEVER score or clear!
    if source_tier == SourceTier.C.value or "rumour" in combined or "unverified social" in combined:
        return {
            "event_type": EventType.MEDIA_RUMOUR_UNVERIFIED.value,
            "direction": EventDirection.UNKNOWN.value,
            "materiality": Materiality.UNKNOWN.value,
            "impact_horizon": ImpactHorizon.UNKNOWN.value,
            "event_status": EventStatus.UNVERIFIED.value,
            "procedural_status": ProceduralStatus.ALLEGATION.value,
            "risk_severity": RiskSeverity.NONE.value,
            "review_status": ReviewStatus.AUTO_STRUCTURED.value,
            "confidence": 0.2,
            "confidence_band": "LOW",
        }

    # Event type classification
    etype = explicit_event_type
    if not etype:
        if any(k in combined for k in ("insolvency", "cirp", "nclt winding", "liquidation")):
            etype = EventType.INSOLVENCY_OR_LIQUIDATION_OR_CIRP.value
        elif any(k in combined for k in ("fraud", "restatement", "accounting irregularit", "whistleblower")):
            etype = EventType.FRAUD_OR_ALLEGATION_OR_RESTATEMENT.value
        elif any(k in combined for k in ("auditor resign", "resignation of statutory auditor", "qualified opinion", "adverse audit")):
            etype = EventType.AUDITOR_APPOINTMENT_OR_RESIGNATION_OR_QUALIFICATION.value
        elif any(k in combined for k in ("default", "debt restructuring", "payment default")):
            etype = EventType.DEBT_DEFAULT_OR_RESTRUCTURING.value
        elif any(k in combined for k in ("order cancel", "contract cancel", "termination of contract", "order loss")):
            etype = EventType.ORDER_CANCELLATION_OR_LOSS.value
        elif any(k in combined for k in ("order award", "new order", "order win", "major order", "bagged order", "letter of award", "contract worth", "won contract")):
            etype = EventType.ORDER_AWARD_OR_NEW_CONTRACT.value
        elif any(k in combined for k in ("usfda approval", "regulatory approval", "dcgi approval", "sebi approval")):
            etype = EventType.REGULATORY_APPROVAL.value
        elif any(k in combined for k in ("sebi order", "regulatory investigation", "show cause", "enforcement", "interim order", "penalty")):
            etype = EventType.REGULATORY_INVESTIGATION_OR_ORDER.value
        elif any(k in combined for k in ("promoter pledge", "pledge creation", "encumbrance", "pledge release")):
            etype = EventType.PROMOTER_PLEDGE_OR_RELEASE.value
        elif any(k in combined for k in ("financial results", "quarterly results", "audited results", "unaudited results")):
            etype = (
                EventType.RESULTS_DATE_SCHEDULED.value
                if any(w in combined for w in ("intimation", "board meeting to consider", "scheduled on"))
                else EventType.QUARTERLY_OR_ANNUAL_RESULTS.value
            )
        elif "board meeting" in combined:
            etype = EventType.BOARD_MEETING_SCHEDULED.value
        elif any(k in combined for k in ("dividend", "buyback")):
            etype = EventType.DIVIDEND_OR_BUYBACK.value
        elif any(k in combined for k in ("bonus", "stock split", "rights issue")):
            etype = EventType.BONUS_OR_SPLIT_OR_RIGHTS.value
        elif any(k in combined for k in ("merger", "demerger", "acquisition", "amalgamation")):
            etype = EventType.ACQUISITION_OR_MERGER_OR_DEMERGER.value
        elif any(k in combined for k in ("credit rating", "downgrade", "upgrade by crisil", "icra")):
            etype = EventType.CREDIT_RATING_ACTION.value
        elif any(k in combined for k in ("guidance", "outlook")):
            etype = EventType.REVENUE_OR_MARGIN_GUIDANCE.value
        else:
            etype = EventType.INVESTOR_OR_ANALYST_MEETING.value

    # Direction, materiality, horizon & risk severity rules
    critical_neg_types = {
        EventType.INSOLVENCY_OR_LIQUIDATION_OR_CIRP.value,
        EventType.DEBT_DEFAULT_OR_RESTRUCTURING.value,
    }
    high_neg_types = {
        EventType.ORDER_CANCELLATION_OR_LOSS.value,
        EventType.AUDITOR_APPOINTMENT_OR_RESIGNATION_OR_QUALIFICATION.value,
        EventType.FRAUD_OR_ALLEGATION_OR_RESTATEMENT.value,
        EventType.REGULATORY_INVESTIGATION_OR_ORDER.value,
    }
    pos_types = {
        EventType.ORDER_AWARD_OR_NEW_CONTRACT.value,
        EventType.ORDER_AMENDMENT_OR_EXPANSION.value,
        EventType.REGULATORY_APPROVAL.value,
        EventType.PRODUCT_LAUNCH_OR_APPROVAL.value,
        EventType.PRODUCTION_OR_CAPACITY_UPDATE.value,
    }

    direction = explicit_direction
    materiality = explicit_materiality
    horizon = explicit_horizon
    severity = RiskSeverity.NONE.value
    review_status = ReviewStatus.AUTO_STRUCTURED.value

    if etype in critical_neg_types:
        direction = direction or EventDirection.NEGATIVE.value
        materiality = materiality or Materiality.HIGH.value
        horizon = horizon or ImpactHorizon.ONE_TO_FIVE_SESSIONS.value
        severity = RiskSeverity.CRITICAL.value
        review_status = ReviewStatus.NEEDS_REVIEW.value
    elif etype in high_neg_types:
        direction = direction or EventDirection.NEGATIVE.value
        materiality = materiality or Materiality.HIGH.value
        horizon = horizon or ImpactHorizon.ONE_TO_FIVE_SESSIONS.value
        # Allegation / interim order -> HIGH + NEEDS_REVIEW (never claims proven misconduct!)
        if proc_status == ProceduralStatus.FINAL_ORDER.value or etype in {
            EventType.ORDER_CANCELLATION_OR_LOSS.value,
            EventType.AUDITOR_APPOINTMENT_OR_RESIGNATION_OR_QUALIFICATION.value,
        }:
            severity = RiskSeverity.CRITICAL.value if etype == EventType.AUDITOR_APPOINTMENT_OR_RESIGNATION_OR_QUALIFICATION.value else RiskSeverity.HIGH.value
        else:
            severity = RiskSeverity.HIGH.value
        review_status = ReviewStatus.NEEDS_REVIEW.value
    elif etype == EventType.PROMOTER_PLEDGE_OR_RELEASE.value:
        if "release" in combined or "revocation" in combined:
            direction = direction or EventDirection.POSITIVE.value
            severity = RiskSeverity.LOW.value
        else:
            direction = direction or EventDirection.NEGATIVE.value
            severity = RiskSeverity.HIGH.value
            review_status = ReviewStatus.NEEDS_REVIEW.value
        materiality = materiality or Materiality.MEDIUM.value
        horizon = horizon or ImpactHorizon.SIX_TO_TWENTY_SESSIONS.value
    elif etype in pos_types:
        direction = direction or EventDirection.POSITIVE.value
        materiality = materiality or Materiality.HIGH.value
        horizon = horizon or ImpactHorizon.ONE_TO_FIVE_SESSIONS.value
        severity = RiskSeverity.NONE.value
    elif etype in {EventType.RESULTS_DATE_SCHEDULED.value, EventType.BOARD_MEETING_SCHEDULED.value, EventType.DIVIDEND_OR_BUYBACK.value, EventType.BONUS_OR_SPLIT_OR_RIGHTS.value}:
        # Do NOT automatically classify dividend or board meeting as bullish!
        direction = direction or EventDirection.NEUTRAL.value
        materiality = materiality or Materiality.LOW.value
        horizon = horizon or ImpactHorizon.CALENDAR_ONLY.value
        severity = RiskSeverity.LOW.value
    else:
        direction = direction or EventDirection.NEUTRAL.value
        materiality = materiality or Materiality.LOW.value
        horizon = horizon or ImpactHorizon.CALENDAR_ONLY.value
        severity = RiskSeverity.NONE.value

    if explicit_direction == EventDirection.NEGATIVE.value and materiality == Materiality.HIGH.value and severity == RiskSeverity.NONE.value:
        severity = RiskSeverity.HIGH.value

    return {
        "event_type": etype,
        "direction": direction,
        "materiality": materiality,
        "impact_horizon": horizon,
        "event_status": EventStatus.CONFIRMED.value if source_tier in {SourceTier.A1.value, SourceTier.A2.value, SourceTier.A3.value} else EventStatus.ANNOUNCED.value,
        "procedural_status": proc_status,
        "risk_severity": severity,
        "review_status": review_status,
        "confidence": 0.92 if source_tier in {SourceTier.A1.value, SourceTier.A2.value} else 0.78,
        "confidence_band": "HIGH" if source_tier in {SourceTier.A1.value, SourceTier.A2.value} else "MEDIUM",
    }


def validate_ai_extraction_proposal(
    proposal: Any,
    *,
    source_text: str,
    cfg: Phase4Config,
) -> dict[str, Any]:
    """Validate an optional LLM structured extraction proposal with strict schema, evidence, & safety checks.

    Guarantees (Section 4.2):
    - Never allows AI to set scores, execute tools, or override blocks.
    - Rejects malformed JSON or missing/unverified evidence quotes -> `REJECTED_EXTRACTION` / `NEEDS_REVIEW`.
    - Flags prompt-injection attempts inside source text or proposal.
    """
    _, src_injections = sanitize_untrusted_text(source_text)
    if not isinstance(proposal, dict):
        return {"valid": False, "review_status": ReviewStatus.REJECTED_EXTRACTION.value, "error": "AI proposal is not a JSON object.", "injection_hits": src_injections}

    # Forbid any score-writing or tool-execution directives inside proposal!
    forbidden_keys = {"score", "awarded_points", "override_block", "execute_tool", "place_order", "buy_signal"}
    found_forbidden = forbidden_keys.intersection({str(k).lower() for k in proposal.keys()})
    if found_forbidden:
        return {
            "valid": False,
            "review_status": ReviewStatus.REJECTED_EXTRACTION.value,
            "error": f"AI proposal attempted forbidden fields: {sorted(found_forbidden)}.",
            "injection_hits": src_injections + sorted(found_forbidden),
        }

    required = ("event_type", "direction", "materiality", "confidence", "evidence_quote", "document_pointer")
    missing = [k for k in required if not proposal.get(k)]
    if missing:
        return {"valid": False, "review_status": ReviewStatus.NEEDS_REVIEW.value, "error": f"Missing required AI schema fields: {missing}.", "injection_hits": src_injections}

    valid_types = {e.value for e in EventType}
    valid_dirs = {e.value for e in EventDirection}
    valid_mats = {e.value for e in Materiality}
    if proposal["event_type"] not in valid_types or proposal["direction"] not in valid_dirs or proposal["materiality"] not in valid_mats:
        return {"valid": False, "review_status": ReviewStatus.REJECTED_EXTRACTION.value, "error": "Invalid enum value in AI extraction proposal.", "injection_hits": src_injections}

    ev_quote = str(proposal["evidence_quote"]).strip()
    if len(ev_quote) < 8 or ev_quote.lower() not in source_text.lower():
        return {
            "valid": False,
            "review_status": ReviewStatus.NEEDS_REVIEW.value,
            "error": "Evidence quote not grounded verbatim in original source text.",
            "injection_hits": src_injections,
        }

    try:
        conf = float(proposal["confidence"])
    except (TypeError, ValueError):
        return {"valid": False, "review_status": ReviewStatus.REJECTED_EXTRACTION.value, "error": "Non-numeric AI confidence.", "injection_hits": src_injections}

    min_conf = float(cfg.news_processing.get("min_ai_confidence_for_auto_structuring", 0.85))
    needs_rev = conf < min_conf or proposal["materiality"] == Materiality.HIGH.value or bool(src_injections)
    return {
        "valid": True,
        "review_status": ReviewStatus.NEEDS_REVIEW.value if needs_rev else ReviewStatus.AUTO_STRUCTURED.value,
        "proposal": {
            "event_type": proposal["event_type"],
            "direction": proposal["direction"],
            "materiality": proposal["materiality"],
            "confidence": conf,
            "evidence_quote": ev_quote[:300],
            "document_pointer": str(proposal["document_pointer"])[:120],
            "summary_label": "MACHINE_ASSISTED_REQUIRES_SOURCE_LINK",
        },
        "injection_hits": src_injections,
    }


def _parse_dt(val: Any, fallback: datetime) -> datetime:
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if isinstance(val, str) and val.strip():
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return fallback


def ingest_announcement_items(
    session: Session,
    *,
    source_code: str,
    source_tier: str,
    fetch_run_id: str | None,
    raw_items: list[dict[str, Any]],
    universe_by_symbol: dict[str, dict[str, Any]],
    universe_by_isin: dict[str, dict[str, Any]],
    cfg: Phase4Config,
    alias_to_symbol: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Ingest, deduplicate, cluster cross-exchange disclosures, version revisions, and link evidence."""
    now = datetime.now(timezone.utc)
    ingested_count = 0
    deduped_count = 0
    clusters_created = 0
    revisions_created = 0
    quarantined_count = 0
    injection_count = 0

    # Social / Tier C ingestion strictly blocked by config!
    if source_tier == SourceTier.C.value and cfg.sources.get("social_unverified", {}).get("ingestion_enabled") is False:
        return {
            "ingested": 0,
            "deduped": 0,
            "clusters_created": 0,
            "revisions_created": 0,
            "quarantined": len(raw_items),
            "injection_hits": 0,
            "note": "Tier C unverified social sources are blocked from ingestion by policy.",
        }

    for raw in raw_items:
        # Malformed PDF / corrupt record isolation (Section 16.3 & 18.1)
        if raw.get("malformed_pdf") or not raw.get("title"):
            quarantined_count += 1
            continue

        member, res_status = resolve_security_entity(
            raw,
            universe_by_symbol=universe_by_symbol,
            universe_by_isin=universe_by_isin,
            alias_to_symbol=alias_to_symbol,
        )
        if res_status == "OUT_OF_UNIVERSE":
            continue

        ext_id = str(raw.get("external_id") or compute_content_hash(raw)[:24])
        src_rev = int(raw.get("source_revision") or 1)
        clean_title, inj_t = sanitize_untrusted_text(str(raw.get("title") or ""))
        clean_body, inj_b = sanitize_untrusted_text(str(raw.get("body") or raw.get("excerpt") or clean_title))
        inj_hits = inj_t + inj_b
        if inj_hits:
            injection_count += len(inj_hits)

        content_hash = compute_content_hash({"title": clean_title, "body": clean_body, "ext_id": ext_id})
        att_checksum = raw.get("attachment_checksum")

        # 1. Exact duplicate check on (source_code, source_external_id, source_revision)
        existing_item = session.scalar(
            select(ResearchSourceItem).where(
                ResearchSourceItem.source_code == source_code,
                ResearchSourceItem.source_external_id == ext_id,
                ResearchSourceItem.source_revision == src_rev,
            )
        )
        if existing_item is not None:
            deduped_count += 1
            continue

        broadcast_dt = _parse_dt(raw.get("exchange_broadcast_at") or raw.get("published_at"), now)
        src_item = ResearchSourceItem(
            source_code=source_code,
            fetch_run_id=fetch_run_id,
            source_external_id=ext_id,
            source_revision=src_rev,
            source_tier=source_tier,
            security_id=member["instrument_id"] if member else None,
            symbol=member["symbol"] if member else str(raw.get("symbol") or "").upper() or None,
            isin=member.get("isin") if member else raw.get("isin"),
            entity_resolution_status=res_status,
            title=clean_title[:512],
            raw_category=raw.get("raw_category"),
            source_url=str(raw.get("source_url") or f"https://exchange.local/{source_code}/{ext_id}"),
            attachment_url=raw.get("attachment_url"),
            attachment_checksum=att_checksum,
            raw_content_hash=content_hash,
            concise_excerpt=clean_body[:500],
            event_occurred_at=_parse_dt(raw["event_occurred_at"], broadcast_dt) if raw.get("event_occurred_at") else None,
            issuer_submitted_at=_parse_dt(raw["issuer_submitted_at"], broadcast_dt) if raw.get("issuer_submitted_at") else None,
            exchange_received_at=_parse_dt(raw["exchange_received_at"], broadcast_dt) if raw.get("exchange_received_at") else None,
            exchange_broadcast_at=broadcast_dt,
            source_published_at=_parse_dt(raw["source_published_at"], broadcast_dt) if raw.get("source_published_at") else broadcast_dt,
            source_updated_at=_parse_dt(raw["source_updated_at"], broadcast_dt) if raw.get("source_updated_at") else None,
            license_display_allowed=bool(raw.get("license_display_allowed", True)),
            extraction_status="NEEDS_REVIEW" if (res_status == "NEEDS_REVIEW" or inj_hits) else "PARSED",
            source_metadata_json=json.dumps({"injection_hits": inj_hits, "facts": raw.get("facts") or {}}),
        )
        session.add(src_item)
        session.flush()
        ingested_count += 1

        if member is None:
            # Ambiguous entity queued for review, never mis-attached!
            continue

        # Deterministic classification
        cls = classify_event_deterministically(
            title=clean_title,
            body=clean_body,
            raw_category=raw.get("raw_category"),
            source_tier=source_tier,
            explicit_event_type=raw.get("event_type"),
            explicit_direction=raw.get("direction"),
            explicit_materiality=raw.get("materiality"),
            explicit_horizon=raw.get("impact_horizon"),
        )
        if raw.get("review_status"):
            cls["review_status"] = raw["review_status"]
        if raw.get("event_status"):
            cls["event_status"] = raw["event_status"]
        if raw.get("risk_severity"):
            cls["risk_severity"] = raw["risk_severity"]
        if inj_hits:
            cls["review_status"] = ReviewStatus.NEEDS_REVIEW.value

        # Build canonical dedupe fingerprint across NSE + BSE + IR:
        # Priority: attachment_checksum -> explicit cluster_key -> (security_id, event_type, broadcast_date, key_entity)
        key_entity = str(raw.get("cluster_key") or re.sub(r"[^a-z0-9]+", "", clean_title.lower())[:36])
        if att_checksum:
            fp = f"ATT:{member['instrument_id']}:{att_checksum}"
        else:
            fp = f"EVT:{member['instrument_id']}:{cls['event_type']}:{broadcast_dt.date().isoformat()}:{key_entity}"

        existing_cluster = session.scalar(
            select(ResearchEventCluster).where(
                ResearchEventCluster.security_id == member["instrument_id"],
                ResearchEventCluster.dedupe_fingerprint == fp,
                ResearchEventCluster.is_current.is_(True),
            )
        )

        # Also check amendment/cancellation of an earlier revision of the SAME external_id
        prior_same_ext = session.scalar(
            select(ResearchSourceItem)
            .where(
                ResearchSourceItem.source_code == source_code,
                ResearchSourceItem.source_external_id == ext_id,
                ResearchSourceItem.source_revision < src_rev,
                ResearchSourceItem.dedupe_cluster_id.is_not(None),
            )
            .order_by(ResearchSourceItem.source_revision.desc())
            .limit(1)
        )
        if existing_cluster is None and prior_same_ext is not None and prior_same_ext.dedupe_cluster_id:
            existing_cluster = session.get(ResearchEventCluster, prior_same_ext.dedupe_cluster_id)

        if existing_cluster is not None:
            # Corroborate or revise without overwriting history!
            src_item.dedupe_cluster_id = existing_cluster.id
            if source_tier in {SourceTier.A1.value, SourceTier.A2.value, SourceTier.A3.value}:
                existing_cluster.corroborated_by_primary = True
                if existing_cluster.source_tier == SourceTier.B.value:
                    existing_cluster.source_tier = source_tier

            if src_rev > existing_cluster.revision_number or raw.get("is_amendment") or raw.get("event_status") in {
                EventStatus.CANCELLED.value,
                EventStatus.SUPERSEDED.value,
            }:
                prior_st = existing_cluster.event_status
                new_st = raw.get("event_status") or cls["event_status"]
                existing_cluster.revision_number += 1
                existing_cluster.event_status = new_st
                existing_cluster.novelty = EventNovelty.CORRECTION.value
                existing_cluster.headline = clean_title[:512]
                if raw.get("direction"):
                    existing_cluster.direction = raw["direction"]
                if raw.get("risk_severity"):
                    existing_cluster.risk_severity = raw["risk_severity"]
                session.add(
                    ResearchEventRevision(
                        event_id=existing_cluster.id,
                        revision_number=existing_cluster.revision_number,
                        prior_status=prior_st,
                        new_status=new_st,
                        changed_fields_json=json.dumps({"headline": clean_title, "status": new_st, "source_revision": src_rev}),
                        reason=str(raw.get("revision_reason") or f"Amended/updated filing rev {src_rev} from {source_code}"),
                        actor="SYSTEM",
                        source_timestamp=broadcast_dt,
                    )
                )
                revisions_created += 1

            # Retain corroborating evidence link!
            session.add(
                ResearchEventEvidence(
                    event_id=existing_cluster.id,
                    source_item_id=src_item.id,
                    source_tier=source_tier,
                    source_url=src_item.source_url,
                    document_pointer=str(raw.get("document_pointer") or "filing:p1"),
                    evidence_excerpt=clean_body[:320],
                    verification_status="VERIFIED" if source_tier in {SourceTier.A1.value, SourceTier.A2.value, SourceTier.A3.value} else "SECONDARY_PENDING",
                    checksum=content_hash,
                )
            )
            deduped_count += 1
        else:
            cluster = ResearchEventCluster(
                security_id=member["instrument_id"],
                symbol=member["symbol"],
                dedupe_fingerprint=fp,
                event_type=cls["event_type"],
                raw_category=raw.get("raw_category"),
                headline=clean_title[:512],
                occurred_at=src_item.event_occurred_at,
                published_at=broadcast_dt,
                effective_from=raw.get("effective_from") if isinstance(raw.get("effective_from"), date) else None,
                effective_to=raw.get("effective_to") if isinstance(raw.get("effective_to"), date) else None,
                direction=cls["direction"],
                materiality=cls["materiality"],
                impact_horizon=cls["impact_horizon"],
                event_status=cls["event_status"],
                procedural_status=cls["procedural_status"],
                source_tier=source_tier,
                corroborated_by_primary=source_tier in {SourceTier.A1.value, SourceTier.A2.value, SourceTier.A3.value},
                novelty=str(raw.get("novelty") or EventNovelty.NEW.value),
                confidence=float(cls["confidence"]),
                confidence_band=cls["confidence_band"],
                review_status=cls["review_status"],
                risk_severity=cls["risk_severity"],
                normalized_facts_json=json.dumps({
                    **(raw.get("facts") or {}),
                    "injection_hits": inj_hits,
                    "source_code": source_code,
                }),
                price_reaction_json=json.dumps(raw.get("price_reaction") or {}),
                ai_metadata_json=json.dumps(raw.get("ai_metadata") or {"llm_used": False}),
                revision_number=1,
                is_current=True,
                taxonomy_version=str(cfg.news_processing.get("event_taxonomy_version", "1.0.0")),
            )
            session.add(cluster)
            session.flush()
            src_item.dedupe_cluster_id = cluster.id
            session.add(
                ResearchEventEvidence(
                    event_id=cluster.id,
                    source_item_id=src_item.id,
                    source_tier=source_tier,
                    source_url=src_item.source_url,
                    document_pointer=str(raw.get("document_pointer") or "filing:p1"),
                    evidence_excerpt=clean_body[:320],
                    verification_status="VERIFIED" if source_tier in {SourceTier.A1.value, SourceTier.A2.value, SourceTier.A3.value} else "SECONDARY_PENDING",
                    checksum=content_hash,
                )
            )
            clusters_created += 1

    session.flush()
    return {
        "ingested": ingested_count,
        "deduped": deduped_count,
        "clusters_created": clusters_created,
        "revisions_created": revisions_created,
        "quarantined": quarantined_count,
        "injection_hits": injection_count,
    }
