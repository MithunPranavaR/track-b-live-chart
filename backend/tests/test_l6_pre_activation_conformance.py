"""Comprehensive 8-Point Pre-Activation Implementation Conformance Test Suite
for Locked `L6_EARNINGS_DRIFT_PEAD` Forward Test.

Covers ALL 8 audit requirements:
1. Filing-time PIT correctness (before-market, intraday, after-market, weekend, holiday, late dissemination, amendments)
2. Execution conformance (exact 60-session sequence, tick rounding, OHLC range & circuit-lock guards, min notional, 10 slots)
3. Suspended / delisted / acquired 3-state handling (EXIT_EXECUTED, CORPORATE_ACTION_SETTLEMENT, UNREALIZABLE_POSITION)
4. Itemised Zerodha CNC cost calculation, once-per-scrip-per-sell-day DP, Income-tax Act 2025 s.196, non-mixing TRI guard
5. Complete candidate logging & deterministic ranking tie-breaks (selected + rejected)
6. Ledger integrity (YAML SHA-256 lock, NO future dates, NO unpublished filings, 3-day spec window, idempotency, independent anchor tamper detection)
7. Non-gating statistical diagnostics alongside untouched 3-condition PASS gate
8. Production ledger guard (scratch replay strictly forbidden on production GENESIS ledger)
"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
import pytest

from app.strategy_evolution.l6_pead_engine import (
    DISPLAY_STRATEGY_NAME,
    L6_NSE_CALENDAR,
    LOCKED_SPEC_EXPECTED_SHA256,
    FilingPitRecord,
    assert_no_unrealizable_in_closed_trades,
    build_holding_session_sequence,
    compute_benchmark_return_non_mixing,
    compute_portfolio_nav_and_drawdown_with_unrealizable_sensitivity,
    compute_zerodha_cnc_itemized_round_trip,
    detect_filing_amendment_status,
    evaluate_paper_entry_fill,
    evaluate_paper_exit_resolution,
    parse_nse_timestamp_ist,
    rank_and_select_l6_candidates,
    resolve_signal_session_from_dissemination,
    round_price_to_nse_tick,
)
from app.services.nse_swing.calendar_service import IST
from scripts.log_l6_pead_forward_signal import (
    DEFAULT_LEDGER_PATH,
    SPEC_PATH,
    append_forward_event,
    evaluate_forward_pass_criteria,
    export_external_anchor_bundle,
    load_locked_spec,
    verify_anchors_against_ledger,
    verify_ledger_hash_chain,
    write_chain_head_anchor,
)


# ---------------------------------------------------------------------------
# ITEM 1: FILING-TIME POINT-IN-TIME CORRECTNESS
# ---------------------------------------------------------------------------

def test_item1_dissemination_timestamp_to_signal_session_all_six_scenarios():
    # 1. Before-market filing on trading day Tue 2027-01-12 08:30 IST -> SAME session 2027-01-12
    t1, c1 = resolve_signal_session_from_dissemination(datetime(2027, 1, 12, 8, 30, 0, tzinfo=IST))
    assert t1 == date(2027, 1, 12) and c1 == "BEFORE_MARKET_SAME_SESSION"

    # 2. Intraday filing on trading day Tue 2027-01-12 13:45 IST -> SAME session 2027-01-12
    t2, c2 = resolve_signal_session_from_dissemination(datetime(2027, 1, 12, 13, 45, 0, tzinfo=IST))
    assert t2 == date(2027, 1, 12) and c2 == "INTRADAY_BEFORE_CLOSE_SAME_SESSION"

    # 3. After-market filing on Tue 2027-01-12 19:00 IST (and exact close 15:30:00) -> NEXT session Wed 2027-01-13!
    # Proves 15:30 close CANNOT be treated as reaction to a 19:00 filing!
    t3, c3 = resolve_signal_session_from_dissemination(datetime(2027, 1, 12, 19, 0, 0, tzinfo=IST))
    assert t3 == date(2027, 1, 13) and c3 == "AT_OR_AFTER_CLOSE_ROLLED_NEXT_SESSION"
    t3b, _ = resolve_signal_session_from_dissemination(datetime(2027, 1, 12, 15, 30, 0, tzinfo=IST))
    assert t3b == date(2027, 1, 13)

    # 4A. Weekend filing (Sat 2027-01-09 14:00 IST) -> Monday 2027-01-11
    t4a, c4a = resolve_signal_session_from_dissemination(datetime(2027, 1, 9, 14, 0, 0, tzinfo=IST))
    assert t4a == date(2027, 1, 11) and "WEEKEND" in c4a

    # 4B. NSE Holiday filing (Republic Day Tue 2027-01-26 11:00 IST) -> Wed 2027-01-27
    t4b, c4b = resolve_signal_session_from_dissemination(datetime(2027, 1, 26, 11, 0, 0, tzinfo=IST))
    assert t4b == date(2027, 1, 27) and "HOLIDAY" in c4b

    # 5. Late exchange dissemination: received 14:00 IST, disseminated 16:15 IST -> MUST use dissemination time -> NEXT session!
    recv_ts = parse_nse_timestamp_ist("12-Jan-2027 14:00:00")
    dissem_ts = parse_nse_timestamp_ist("12-Jan-2027 16:15:00")
    assert recv_ts is not None and dissem_ts is not None
    t5, _ = resolve_signal_session_from_dissemination(dissem_ts)
    assert t5 == date(2027, 1, 13)

    # Date-only string MUST return None (never silently treated as intraday!)
    assert parse_nse_timestamp_ist("12-Jan-2027") is None


def test_item1_amendment_cannot_overwrite_original_pit_signal():
    orig = FilingPitRecord(
        filing_id="INT:1001", symbol="TCS", isin="INE467B01029", period_end_date=date(2026, 12, 31),
        consolidated="Consolidated", filing_sub_type="New",
        received_ts_ist=datetime(2027, 1, 12, 18, 0, tzinfo=IST),
        dissemination_ts_ist=datetime(2027, 1, 12, 18, 0, 20, tzinfo=IST),
        signal_session=date(2027, 1, 13), timing_classification="AT_OR_AFTER_CLOSE_ROLLED_NEXT_SESSION",
        source_endpoint="nse_integrated_filing_results", xbrl_url="https://example/1.xml",
        document_sha256="a" * 64, revenue_cr=65000.0, pat_cr=13000.0,
        prior_year_revenue_cr=55000.0, prior_year_pat_cr=10000.0, rev_yoy_pct=18.18, pat_yoy_pct=30.0,
    )
    seen = {orig.canonical_quarter_key: orig.filing_id}
    revised = FilingPitRecord(
        **{**orig.__dict__, "filing_id": "INT:1099", "filing_sub_type": "Revision", "document_sha256": "b" * 64, "pat_cr": 11000.0}
    )
    is_amend, reason = detect_filing_amendment_status(revised, seen)
    assert is_amend is True
    assert "INT:1001" in (reason or "")


# ---------------------------------------------------------------------------
# ITEM 2: EXECUTION CONFORMANCE (EXACT 60-SESSION COUNT + OHLC & CIRCUIT GUARDS)
# ---------------------------------------------------------------------------

def test_item2_exact_60_session_counting_and_execution_guards():
    # Exact 60-session numbered sequence (Holding Day 1 -> Holding Day 60, skipping weekends & 2027 NSE holidays!)
    seq = build_holding_session_sequence(date(2027, 1, 12), holding_sessions=60, calendar=L6_NSE_CALENDAR)
    assert len(seq) == 60
    assert seq[0] == date(2027, 1, 13)            # Holding Day 1 = T+1
    assert date(2027, 1, 26) not in seq           # Republic Day excluded!
    assert all(L6_NSE_CALENDAR.is_trading_day(d) for d in seq)
    assert len(set(seq)) == 60

    # Tick rounding: UP on BUY, DOWN on SELL (0.01 below Rs 250, 0.05 at/above Rs 250)
    assert round_price_to_nse_tick(100.151, side="BUY") == 100.16
    assert round_price_to_nse_tick(100.159, side="SELL") == 100.15
    assert round_price_to_nse_tick(500.01, side="BUY") == 500.05
    assert round_price_to_nse_tick(500.04, side="SELL") == 500.00

    # Normal liquid bar fills cleanly inside [low, high]
    ev_ok = evaluate_paper_entry_fill({"open": 500.0, "high": 512.0, "low": 495.0, "close": 508.0, "volume": 120_000, "prev_close": 490.0})
    assert ev_ok.executed is True
    assert ev_ok.fill_price == 500.75  # 500 * 1.0015 = 500.75 exact tick!
    assert ev_ok.quantity == 199       # floor(100_000 / 500.75) = 199 integer shares
    assert ev_ok.notional_inr >= 10_000.0

    # Upper-circuit locked bar MUST NOT fill!
    ev_uc = evaluate_paper_entry_fill({"open": 525.0, "high": 525.0, "low": 525.0, "close": 525.0, "volume": 5000, "prev_close": 500.0})
    assert ev_uc.executed is False and ev_uc.status == "UNFILLED_UPPER_CIRCUIT"

    # Slipped fill outside daily [low, high] MUST NOT fill!
    ev_oor = evaluate_paper_entry_fill({"open": 500.0, "high": 500.20, "low": 480.0, "close": 485.0, "volume": 50_000, "prev_close": 495.0})
    assert ev_oor.executed is False and ev_oor.status == "UNFILLED_SLIPPAGE_OUT_OF_RANGE"

    # Below min notional Rs 10,000 (e.g. ultra-high price Rs 120,000 stock with 100k slot -> qty=0) MUST reject!
    ev_min = evaluate_paper_entry_fill({"open": 120_000.0, "high": 122_000.0, "low": 119_000.0, "close": 121_000.0, "volume": 500})
    assert ev_min.executed is False and ev_min.status == "REJECTED_MIN_NOTIONAL"


# ---------------------------------------------------------------------------
# ITEM 3: SUSPENDED, DELISTED & ACQUIRED 3-STATE RESOLUTION
# ---------------------------------------------------------------------------

def test_item3_three_distinct_exit_and_suspension_outcomes():
    # 1. Normal tradable close -> EXIT_EXECUTED
    ex1 = evaluate_paper_exit_resolution(
        {"open": 580.0, "high": 595.0, "low": 575.0, "close": 590.0, "volume": 200_000, "prev_close": 585.0},
        session_date=date(2027, 4, 12),
    )
    assert ex1.outcome_type == "EXIT_EXECUTED" and ex1.is_position_closed is True
    assert ex1.fill_price == round_price_to_nse_tick(590.0 * 0.9985, side="SELL")

    # 2. Verified acquisition/merger settlement -> CORPORATE_ACTION_SETTLEMENT
    ex2 = evaluate_paper_exit_resolution(
        None,
        session_date=date(2027, 4, 12),
        corporate_action_settlement={"verified_settlement_price": 620.0, "circular_ref": "NSE/CML/2027/0412"},
    )
    assert ex2.outcome_type == "CORPORATE_ACTION_SETTLEMENT" and ex2.is_position_closed is True
    assert ex2.fill_price == 620.0 and ex2.settlement_reference == "NSE/CML/2027/0412"

    # 3. Suspended / delisted without verified payout -> UNREALIZABLE_POSITION (NEVER books last close as sale!)
    ex3 = evaluate_paper_exit_resolution(
        None,
        session_date=date(2027, 4, 12),
        last_recorded_close=100.0,
        is_suspended_or_delisted=True,
    )
    assert ex3.outcome_type == "UNREALIZABLE_POSITION" and ex3.is_position_closed is False
    assert ex3.fill_price is None
    assert ex3.valuation_status == "STALE_UNREALIZABLE"
    assert ex3.valuation_uncertainty_low_inr == 0.0 and ex3.valuation_uncertainty_high_inr == 100.0

    # 4. Lower-circuit locked on due exit date -> EXIT_DEFERRED_CIRCUIT_OR_RANGE (NO fabricated exit!)
    ex4 = evaluate_paper_exit_resolution(
        {"open": 450.0, "high": 450.0, "low": 450.0, "close": 450.0, "volume": 1000, "prev_close": 475.0},
        session_date=date(2027, 4, 12),
    )
    assert ex4.outcome_type == "EXIT_DEFERRED_CIRCUIT_OR_RANGE" and ex4.is_position_closed is False


# ---------------------------------------------------------------------------
# ITEM 4: ITEMISED ZERODHA COSTS, ONCE-PER-SCRIP-DAY DP, TAX 2025 s.196 & NON-MIXING TRI
# ---------------------------------------------------------------------------

def test_item4_itemized_zerodha_costs_dp_dedup_tax_and_non_mixing_benchmark():
    # Exact independent hand calculation: 200 shares buy @ Rs 500.75 (raw 500.00) -> sell @ Rs 559.15 (raw 560.00) in 2027
    c1 = compute_zerodha_cnc_itemized_round_trip(
        symbol="INFY", isin="INE009A01021", quantity=200,
        entry_raw_open=500.0, entry_fill_price=500.75,
        exit_raw_close=560.0, exit_fill_price=559.15,
        entry_date=date(2027, 1, 13), exit_date=date(2027, 4, 12),
        dp_already_charged_for_scrip_day=False, broker_profile="ZERODHA",
    )
    assert c1["buy_turnover_inr"] == 100_150.0
    assert c1["sell_turnover_inr"] == 111_830.0
    assert c1["totals"]["brokerage_inr"] == 0.0
    assert c1["buy_leg"]["stt_inr"] == 100.15
    assert c1["sell_leg"]["stt_inr"] == 111.83
    assert c1["buy_leg"]["stamp_duty_inr"] == 15.02
    assert c1["sell_leg"]["stamp_duty_inr"] == 0.0
    assert c1["sell_leg"]["dp_charge_inr"] == 15.34
    assert "Income-tax Act, 2025, Section 196" in c1["pnl"]["tax_methodology_label"]
    assert "NOT a statutory annual personal tax calculation" in c1["pnl"]["tax_methodology_label"]

    # Second sell of SAME scrip on SAME day -> DP MUST be Rs 0.00!
    c2 = compute_zerodha_cnc_itemized_round_trip(
        symbol="INFY", isin="INE009A01021", quantity=100,
        entry_raw_open=500.0, entry_fill_price=500.75,
        exit_raw_close=560.0, exit_fill_price=559.15,
        entry_date=date(2027, 1, 13), exit_date=date(2027, 4, 12),
        dp_already_charged_for_scrip_day=True, broker_profile="ZERODHA",
    )
    assert c2["sell_leg"]["dp_charge_inr"] == 0.0
    assert c2["sell_leg"]["dp_deduplicated_same_scrip_day"] is True

    # Non-mixing benchmark guard: mixing TRI and price-index MUST raise!
    with pytest.raises(ValueError, match="BENCHMARK SERIES MIXING FORBIDDEN"):
        compute_benchmark_return_non_mixing(
            entry_value=26000.0, exit_value=21000.0,
            entry_series_type="OFFICIAL_NSE_MIDSML400_TRI",
            exit_series_type="FALLBACK_PRICE_INDEX_PLUS_SYNTHETIC_DIV_PROXY",
        )
    bm_ok = compute_benchmark_return_non_mixing(
        entry_value=26000.0, exit_value=28600.0,
        entry_series_type="OFFICIAL_NSE_MIDSML400_TRI",
        exit_series_type="OFFICIAL_NSE_MIDSML400_TRI",
    )
    assert bm_ok["gross_ret_pct"] == 10.0
    assert bm_ok["post_tax_ret_pct"] == 8.0


# ---------------------------------------------------------------------------
# ITEM 5: COMPLETE CANDIDATE LOGGING & DETERMINISTIC RANKING
# ---------------------------------------------------------------------------

def test_item5_signal_completeness_and_deterministic_ranking():
    cands = [
        {"symbol": f"STK{i:02d}", "day0_ret_pct": 3.0 + (i % 6) * 1.1, "tv60_cr": 10.0 + i * 2.0}
        for i in range(12)
    ]
    # 2 already open (including STK05 which is a duplicate!) -> 8 slots free, 12 candidates
    open_syms = {"ALREADY1", "STK05"}
    res_a = rank_and_select_l6_candidates(cands, open_symbols=open_syms, max_concurrent_positions=10)
    res_b = rank_and_select_l6_candidates(list(reversed(cands)), open_symbols=open_syms, max_concurrent_positions=10)

    # 100% deterministic regardless of input order!
    assert [(r["symbol"], r["signal_rank"], r["selection_decision"], r["rejection_reason"]) for r in res_a] == [
        (r["symbol"], r["signal_rank"], r["selection_decision"], r["rejection_reason"]) for r in res_b
    ]
    assert len(res_a) == 12
    assert sum(1 for r in res_a if r["selection_decision"] == "SELECTED_FOR_T_PLUS_1_ENTRY") == 8
    assert sum(1 for r in res_a if r["rejection_reason"] == "DUPLICATE_OPEN_SYMBOL") == 1
    assert sum(1 for r in res_a if r["rejection_reason"] == "CAPACITY_FULL_10_SLOTS") == 3


# ---------------------------------------------------------------------------
# ITEMS 6 & 7: LEDGER INTEGRITY, FUTURE-DATE BLOCK, 3-DAY WINDOW, ANCHORS & DIAGNOSTICS
# ---------------------------------------------------------------------------

def test_items6_and_7_ledger_future_block_3day_window_idempotency_anchors_and_diagnostics(tmp_path: Path):
    spec, sha = load_locked_spec(SPEC_PATH, enforce_expected_sha256=True)
    assert sha == LOCKED_SPEC_EXPECTED_SHA256
    assert DISPLAY_STRATEGY_NAME == "L6 — Earnings Growth and Post-Announcement Drift (PEAD-inspired)"

    ledger = tmp_path / "l6_conformance_ledger.jsonl"
    anchor = tmp_path / "l6_conformance_anchors.jsonl"
    now = datetime(2027, 1, 15, 18, 30, tzinfo=IST)

    # Future-dated signal MUST raise!
    with pytest.raises(ValueError, match="FUTURE DATE FORBIDDEN"):
        append_forward_event(
            event_type="SIGNAL_LOGGED", symbol="TCS", signal_date=date(2027, 1, 16),
            payload={"filing_id": "F1"}, ledger_path=ledger, now_ist=now,
        )

    # Unpublished filing (dissemination > now) MUST raise!
    with pytest.raises(ValueError, match="UNPUBLISHED FILING FORBIDDEN"):
        append_forward_event(
            event_type="SIGNAL_LOGGED", symbol="TCS", signal_date=date(2027, 1, 15),
            payload={"filing_id": "F2"}, ledger_path=ledger, now_ist=now,
            dissemination_ts_ist=datetime(2027, 1, 15, 20, 0, tzinfo=IST),
        )

    # Backfill > 3 calendar days (4 days old) MUST raise!
    with pytest.raises(ValueError, match="BACKFILL FORBIDDEN"):
        append_forward_event(
            event_type="SIGNAL_LOGGED", symbol="TCS", signal_date=date(2027, 1, 11),
            payload={"filing_id": "F3"}, ledger_path=ledger, now_ist=now,
        )

    # Production ledger scratch replay guard MUST raise!
    with pytest.raises(ValueError, match="PRODUCTION LEDGER GUARD"):
        append_forward_event(
            event_type="SIGNAL_LOGGED", symbol="TCS", signal_date=date(2024, 1, 15),
            payload={"filing_id": "F4"}, ledger_path=DEFAULT_LEDGER_PATH, allow_historical_scratch_replay=True,
        )

    # 3-day weekend/holiday catch-up window (matches spec!) succeeds cleanly with lag_calendar_days=3
    r1 = append_forward_event(
        event_type="SIGNAL_LOGGED", symbol="INFY", signal_date=date(2027, 1, 12),
        payload={"filing_id": "INT:55", "rev_yoy_pct": 16.0, "pat_yoy_pct": 29.0},
        ledger_path=ledger, now_ist=now, dissemination_ts_ist=datetime(2027, 1, 12, 14, 0, tzinfo=IST),
        dedup_key="SIGNAL_LOGGED:2027-01-12:INFY:INT:55",
    )
    assert r1["seq"] == 1 and r1["lag_calendar_days"] == 3

    # Restart idempotency: re-appending same dedup_key returns existing record without creating seq 2!
    r1_dup = append_forward_event(
        event_type="SIGNAL_LOGGED", symbol="INFY", signal_date=date(2027, 1, 12),
        payload={"filing_id": "INT:55", "rev_yoy_pct": 16.0, "pat_yoy_pct": 29.0},
        ledger_path=ledger, now_ist=now, dissemination_ts_ist=datetime(2027, 1, 12, 14, 0, tzinfo=IST),
        dedup_key="SIGNAL_LOGGED:2027-01-12:INFY:INT:55",
    )
    assert r1_dup["seq"] == 1 and verify_ledger_hash_chain(ledger)[1] == 1

    # Write independent anchor -> verifies cleanly; FULL REWRITE of ledger caught by anchor!
    write_chain_head_anchor(session_date=date(2027, 1, 15), ledger_path=ledger, anchor_paths=[anchor], now_ist=now)
    assert verify_anchors_against_ledger(ledger_path=ledger, anchor_path=anchor)["valid"] is True

    # Simulate an attacker completely rewriting the local ledger and recomputing its full hash chain!
    ledger.unlink()
    append_forward_event(
        event_type="SIGNAL_LOGGED", symbol="FAKEWIN", signal_date=date(2027, 1, 15),
        payload={"filing_id": "INT:999"}, ledger_path=ledger, now_ist=now,
    )
    assert verify_ledger_hash_chain(ledger)[0] is True  # local chain alone looks valid!
    anc_chk = verify_anchors_against_ledger(ledger_path=ledger, anchor_path=anchor)
    assert anc_chk["valid"] is False and "HISTORICAL_REWRITE_DETECTED" in anc_chk["reason"]

    # Item 7: Non-gating diagnostics populated alongside untouched 3-condition PASS gate
    trades = [
        {"symbol": f"CO{i % 15}", "sector": "IT" if i % 2 == 0 else "AUTO", "period_end_date": f"2027-0{((i % 3) + 1) * 3}-30",
         "entry_date": f"2027-{(i % 12) + 1:02d}-10", "post_tax_excess_vs_midsml400_pct": 2.5}
        for i in range(40)
    ]
    eval_res = evaluate_forward_pass_criteria(
        trades, portfolio_max_dd_pct=-14.0, index_max_dd_pct=-12.0,
        all_signals_evaluated=[{"rejection_reason": None}] * 40 + [{"rejection_reason": "CAPACITY_FULL_10_SLOTS"}] * 10,
        cumulative_portfolio_return_pct=45.0, cumulative_ms400_tri_return_pct=28.0,
    )
    assert eval_res["verdict"] == "PASS_PROSPECTIVE_FORWARD_GATE"
    diag = eval_res["non_gating_diagnostics"]
    assert diag["unique_companies"] == 15
    assert diag["signal_rejection_rate_due_to_capacity_pct"] == 20.0
    assert diag["independent_market_episodes"] is not None
    assert diag["effective_sample_size_kish_neff"] is not None
    assert "NOT automatically 40 independent" in diag["independence_warning"]


# ---------------------------------------------------------------------------
# CLOSURE TASKS 3, 4 & 5: CHAINED ANCHORS, UNREALIZABLE NAV/DD & RUNNER FAIL-SAFES
# ---------------------------------------------------------------------------

def test_task3_chained_local_anchors_and_external_bundle_export(tmp_path: Path):
    ledger = tmp_path / "l6_anc_ledger.jsonl"
    anchor = tmp_path / "l6_anc_chain.jsonl"
    now1 = datetime(2027, 1, 15, 18, 30, tzinfo=IST)
    now2 = datetime(2027, 1, 16, 18, 30, tzinfo=IST)

    # Day 1: GENESIS anchor -> Day 2: post-signal anchor (chained via prev_anchor_sha256!)
    a1 = write_chain_head_anchor(session_date=date(2027, 1, 15), ledger_path=ledger, anchor_paths=[anchor], now_ist=now1)
    assert a1["anchor_seq"] == 1
    assert a1["prev_anchor_sha256"] == "ANCHOR_GENESIS"
    assert a1["anchor_scope"] == "LOCAL_TAMPER_EVIDENCE_ONLY_NOT_EXTERNAL_IMMUTABLE"

    append_forward_event(
        event_type="SIGNAL_LOGGED", symbol="TCS", signal_date=date(2027, 1, 16),
        payload={"filing_id": "INT:700"}, ledger_path=ledger, now_ist=now2,
    )
    a2 = write_chain_head_anchor(session_date=date(2027, 1, 16), ledger_path=ledger, anchor_paths=[anchor], now_ist=now2)
    assert a2["anchor_seq"] == 2
    assert a2["prev_anchor_sha256"] == a1["anchor_sha256"]
    assert verify_anchors_against_ledger(ledger_path=ledger, anchor_path=anchor)["valid"] is True

    # Deleting anchor line 1 breaks prev_anchor_sha256 chain on line 2!
    lines = anchor.read_text(encoding="utf-8").splitlines()
    anchor.write_text(lines[1] + "\n", encoding="utf-8")
    chk_del = verify_anchors_against_ledger(ledger_path=ledger, anchor_path=anchor)
    assert chk_del["valid"] is False and "BROKEN_ANCHOR_CHAIN" in chk_del["reason"]

    # External attestation bundle contains spec SHA-256, locking commit, ledger head & self-hash
    bundle = export_external_anchor_bundle(ledger_path=ledger, now_ist=now2)
    assert bundle["spec_sha256"] == LOCKED_SPEC_EXPECTED_SHA256
    assert bundle["locking_commit_sha"] == "2907ed49036cadbc92825a2c68180d4a1994eb21"
    assert bundle["ledger_records"] == 1
    assert len(bundle["bundle_sha256"]) == 64


def test_task4_unrealizable_position_nav_drawdown_sensitivity_and_contamination_guard():
    # 1. Hard guard: UNREALIZABLE_POSITION MUST NEVER enter completed-trade PASS metrics!
    with pytest.raises(ValueError, match="UNREALIZABLE_POSITION_CONTAMINATION"):
        evaluate_forward_pass_criteria(
            [{"symbol": "SUSPCO", "outcome_type": "UNREALIZABLE_POSITION", "post_tax_excess_vs_midsml400_pct": 0.0}],
            portfolio_max_dd_pct=-5.0,
            index_max_dd_pct=-5.0,
        )

    # 2. NAV & Drawdown sensitivity prevents stale prices from disguising impairment!
    d1, d2, d3 = date(2027, 2, 1), date(2027, 3, 1), date(2027, 4, 1)
    sens = compute_portfolio_nav_and_drawdown_with_unrealizable_sensitivity(
        initial_capital_inr=1_000_000.0,
        realized_cumulative_pnl_by_date={d1: 0.0, d2: 20_000.0, d3: 20_000.0},
        active_tradable_mtm_by_date={d1: 0.0, d2: 0.0, d3: 0.0},
        unresolved_positions=[
            {
                "symbol": "SUSPCO",
                "quantity": 1000,
                "entry_cost_inr": 100_000.0,
                "last_recorded_close": 100.0,  # stale last trade equals cost!
                "marked_unrealizable_date": d3,
            }
        ],
    )
    assert sens["unresolved_position_count"] == 1
    assert sens["uncertainty_interval_unresolved_value_inr"] == [0.0, 100_000.0]
    # Under stale upper bound: NAV=10.20L, DD=0.0%; under conservative Rs 0 mark: NAV=9.20L, DD=-9.80%!
    assert sens["sensitivity_scenarios"]["stale_upper_bound_non_executable"]["max_drawdown_pct"] == 0.0
    assert sens["sensitivity_scenarios"]["conservative_mark_zero"]["ending_nav_inr"] == 920_000.0
    assert sens["sensitivity_scenarios"]["conservative_mark_zero"]["max_drawdown_pct"] == -9.8
    assert sens["sensitivity_scenarios"]["midpoint_50pct_haircut"]["ending_nav_inr"] == 970_000.0


def test_task5_runner_skips_holiday_cleanly_without_writing_production_ledger(tmp_path: Path):
    from scripts.run_l6_pead_daily_runner import run_live_eod_session

    tmp_ledger = tmp_path / "l6_holiday_ledger.jsonl"
    tmp_run_log = tmp_path / "l6_holiday_run_log.jsonl"
    tmp_alerts = tmp_path / "l6_holiday_alerts.jsonl"

    # Republic Day 2027-01-26 is an official NSE holiday -> skipped cleanly with exit code 0!
    summary, code = run_live_eod_session(
        session_date=date(2027, 1, 26),
        ledger_path=tmp_ledger,
        run_log_path=tmp_run_log,
        alerts_path=tmp_alerts,
    )
    assert code == 0
    assert summary["status"] == "NON_TRADING_DAY_SKIPPED"
    assert summary["session_type"] == "HOLIDAY"
    assert not tmp_ledger.exists()  # zero ledger writes on holiday!
    assert tmp_run_log.exists()     # run log recorded cleanly!

