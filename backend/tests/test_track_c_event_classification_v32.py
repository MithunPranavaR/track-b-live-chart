"""Track C — Event Quality v3.2 Classification Precision Regression Tests & Audit Contract."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.pattern_event_intel.event_engine import classify_event_to_412_detailed


def test_bug1_crisil_issuer_name_never_self_triggers_credit_rating():
    # CRISIL Limited posting an analyst/investor meet or dividend MUST NOT be classified as credit_rating_watch_review (136)!
    sid1, _, _, _, nature1, _ = classify_event_to_412_detailed(
        source_code="NSE_ANNOUNCEMENTS_ARCHIVE",
        raw_category="Analysts/Institutional Investor Meet/Con. Call Updates",
        headline="Analysts/Institutional Investor Meet: CRISIL Limited has informed the Exchange about Investor Meet",
        symbol="CRISIL",
        company_name="CRISIL Limited",
    )
    assert sid1 != 136 and sid1 in {299, 300, 301, 302}
    assert nature1 == "NEWS_OR_FILING_EVENT"

    sid2, _, _, _, _, _ = classify_event_to_412_detailed(
        source_code="NSE_ANNOUNCEMENTS_ARCHIVE",
        raw_category="Outcome of Board Meeting",
        headline="Outcome of Board Meeting: CRISIL Limited has informed the Exchange regarding Interim Dividend",
        symbol="CRISIL",
        company_name="CRISIL Limited",
    )
    assert sid2 != 136 and sid2 == 27

    # Genuine credit rating filing by another company mentioning CRISIL WITH rating context DOES map to 133/134/136/138!
    sid_up, dir_up, _, _, _, _ = classify_event_to_412_detailed(
        source_code="NSE_ANNOUNCEMENTS_ARCHIVE",
        raw_category="Credit Rating",
        headline="Credit Rating Upgrade: CRISIL has upgraded the long-term credit rating to AAA/Stable",
        symbol="RELIANCE",
        company_name="Reliance Industries Limited",
    )
    assert sid_up == 133 and dir_up == "POSITIVE"

    sid_wd, _, _, _, _, _ = classify_event_to_412_detailed(
        source_code="NSE_CREDIT_RATINGS_OFFICIAL",
        raw_category="Credit Rating",
        headline="Credit rating withdrawn at company's request",
        symbol="TCS",
    )
    assert sid_wd == 138  # rating_agency_withdrawal (NOT 137 default_rating!)


def test_bug2_sector_index_shock_never_mislabeled_as_supply_chain_news():
    sid, direction, _, _, nature, rule = classify_event_to_412_detailed(
        source_code="NSE_MACRO_SECTOR_SHOCKS_LOCAL",
        raw_category="Official Sector Index Shock",
        headline="Official Sector Index Shock: NIFTY_AUTO +3.30% single-session move",
        symbol="MARUTI",
    )
    assert sid == 0
    assert sid != 360 and sid != 350
    assert nature == "MARKET_PRICE_SHOCK"
    assert direction == "POSITIVE"
    assert rule == "V32_MARKET_PRICE_SHOCK_SEPARATED"


def test_bug3_generic_orders_and_gst_never_mislabeled_as_supreme_court():
    # Generic litigation/orders MUST NOT map to 270 (supreme_court_judgement)!
    sid_gen, _, _, _, _, _ = classify_event_to_412_detailed(
        source_code="NSE_ANNOUNCEMENTS_ARCHIVE",
        raw_category="Action(s) initiated or orders passed",
        headline="Action(s) initiated or orders passed: Alkem Laboratories Limited has informed the Exchange about orders passed",
        symbol="ALKEM",
    )
    assert sid_gen == 286 and sid_gen != 270

    sid_lit, _, _, _, _, _ = classify_event_to_412_detailed(
        source_code="NSE_ANNOUNCEMENTS_ARCHIVE",
        raw_category="Pendency of Litigation(s)/dispute(s)",
        headline="Pendency of Litigation(s)/dispute(s) or the outcome impacting the Company: Tata Steel Limited",
        symbol="TATASTEEL",
    )
    assert sid_lit == 268 and sid_lit != 270

    sid_gst, _, _, _, _, _ = classify_event_to_412_detailed(
        source_code="NSE_ANNOUNCEMENTS_ARCHIVE",
        raw_category="Action(s) taken or orders passed",
        headline="Action(s) taken or orders passed: Penalty order received under CGST Act",
        symbol="BHARTIARTL",
    )
    assert sid_gst == 263 and sid_gst != 270

    sid_hc, _, _, _, _, _ = classify_event_to_412_detailed(
        source_code="NSE_ANNOUNCEMENTS_ARCHIVE",
        raw_category="Litigation",
        headline="Hon'ble High Court of Bombay dismissed the writ petition",
        symbol="LT",
    )
    assert sid_hc == 271 and sid_hc != 270

    # Explicit Supreme Court mention DOES map to 270!
    sid_sc, _, _, _, _, _ = classify_event_to_412_detailed(
        source_code="NSE_ANNOUNCEMENTS_ARCHIVE",
        raw_category="Litigation",
        headline="Order passed by the Hon'ble Supreme Court of India in AGR matter",
        symbol="BHARTIARTL",
    )
    assert sid_sc == 270


def test_bug4_sast_pit_promoter_acquisitions_vs_reg31a_reclassification():
    # SAST Reg 29 Promoter Acquisition (Open Market) -> 225 (NOT 232 promoter_reclassification!)
    sid_sast_buy, dir_b, _, _, _, _ = classify_event_to_412_detailed(
        source_code="NSE_SAST_REG29_OFFICIAL",
        raw_category="SAST Reg 29",
        headline="SAST Reg 29 (Promoter) Acquisition: CM Airtime Promotion LLP (0.01% stake, Open Market)",
        symbol="BHARTIARTL",
    )
    assert sid_sast_buy == 225 and sid_sast_buy != 232 and dir_b == "POSITIVE"

    # SEBI PIT Promoter Group Market Sale -> 226 (NOT 233 promoter_group_reclassification!)
    sid_pit_sell, dir_s, _, _, _, _ = classify_event_to_412_detailed(
        source_code="NSE_INSIDER_PIT_OFFICIAL",
        raw_category="SEBI PIT",
        headline="SEBI PIT Promoter Group: PETERHOUSE INVESTMENTS INDIA LIMITED — Sell (Market Sale)",
        symbol="INDUSINDBK",
    )
    assert sid_pit_sell == 226 and sid_pit_sell != 233 and dir_s == "NEGATIVE"

    # Non-promoter Mutual Fund SAST -> 241, Insurance -> 242, FPI -> 239
    assert classify_event_to_412_detailed(
        source_code="NSE_SAST_REG29_OFFICIAL",
        raw_category="SAST",
        headline="SAST Reg 29 (Substantial Holder) Acquisition: SBI Mutual Fund",
    )[0] == 241
    assert classify_event_to_412_detailed(
        source_code="NSE_SAST_REG29_OFFICIAL",
        raw_category="SAST",
        headline="SAST Reg 29 (Substantial Holder) Acquisition: Life Insurance Corporation of India",
    )[0] == 242
    assert classify_event_to_412_detailed(
        source_code="NSE_SAST_REG29_OFFICIAL",
        raw_category="SAST",
        headline="SAST Reg 29 (Substantial Holder) Acquisition: GLAS Agency (Hong Kong) Limited",
    )[0] == 239

    # Genuine SEBI Reg 31A Reclassification DOES map to 232!
    sid_reg31a, _, _, _, _, _ = classify_event_to_412_detailed(
        source_code="NSE_ANNOUNCEMENTS_ARCHIVE",
        raw_category="Reclassification",
        headline="Application for reclassification of promoter under Regulation 31A of SEBI LODR",
        symbol="WIPRO",
    )
    assert sid_reg31a == 232


def test_bonus_id316_clarification_and_id218_aoa_fixed():
    # Clarification / Corrigendum MUST NOT map to 316 (analyst_recommendation_change)!
    sid_clar = classify_event_to_412_detailed(
        source_code="NSE_ANNOUNCEMENTS_ARCHIVE",
        raw_category="Clarification",
        headline="Clarification on news item appearing in media",
    )[0]
    assert sid_clar != 316

    # Amendment to AoA/MoA MUST NOT map to 218 (whistleblower_complaint)!
    sid_aoa = classify_event_to_412_detailed(
        source_code="NSE_ANNOUNCEMENTS_ARCHIVE",
        raw_category="Amendments to Memorandum/Articles",
        headline="Amendment to AoA and Alteration of Memorandum of Association",
    )[0]
    assert sid_aoa != 218 and sid_aoa == 82


def test_live_track_c_classification_audit_v32_endpoint():
    client = TestClient(app)
    r = client.get("/api/nse-swing/intel/audit/classification-v32")
    assert r.status_code == 200
    d = r.json()
    assert d["audit_version"] == "3.2.0"
    assert d["total_events_audited"] >= 100_000
    assert d["total_events_reclassified"] > 0
    assert d["traceable_source_documents_preserved"] >= 100_000

    natures = d.get("live_event_nature_breakdown") or d.get("event_nature_breakdown") or {}
    assert natures.get("MARKET_PRICE_SHOCK", 0) >= 1000
    assert natures.get("NEWS_OR_FILING_EVENT", 0) >= 90_000

    bugs = {b["bug_id"]: b for b in d["bug_fixes"]}
    assert bugs["BUG_1_CRISIL_SUBSTRING_POLLUTION"]["after_crisil_issuer_rows"] == 0
    assert bugs["BUG_2_MARKET_SHOCK_AS_SUPPLY_CHAIN_NEWS"]["after_total_rows"] == 0
    assert bugs["BUG_3_GENERIC_ORDERS_AS_SUPREME_COURT"]["after_total_rows"] < 50
    assert bugs["BUG_4_SAST_PROMOTER_AS_RECLASSIFICATION"]["after_promoter_reclass_rows"] < 100
    assert bugs["BUG_4_SAST_PROMOTER_AS_RECLASSIFICATION"]["after_promoter_buy_rows"] > 500

    assert len(d["source_acquisition_plan"]) >= 7
    assert len(d["precision_review_samples"]) >= 25
