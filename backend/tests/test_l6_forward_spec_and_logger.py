"""Unit Tests for Locked L6_EARNINGS_DRIFT_PEAD Prospective Forward-Test Spec & Append-Only Logger."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import pytest

from scripts.log_l6_pead_forward_signal import (
    SPEC_PATH,
    append_forward_event,
    evaluate_forward_pass_criteria,
    load_locked_spec,
    verify_ledger_hash_chain,
)

IST = timezone(timedelta(hours=5, minutes=30))


def test_locked_l6_spec_exists_before_jan8_2027_and_matches_phase24():
    assert SPEC_PATH.exists()
    spec, sha = load_locked_spec(SPEC_PATH)
    assert len(sha) == 64
    assert spec["committed_date_ist"] < "2027-01-08"
    assert spec["execution_mode"] == "PAPER_ONLY_ZERO_LIVE_ORDERS"
    assert spec["exit_rules"]["holding_horizon_trading_sessions"] == 60
    assert spec["exit_rules"]["stop_loss"] is None
    assert spec["exit_rules"]["trailing_stop"] is None
    assert spec["pass_criteria_locked"]["min_closed_trades"] == 40
    assert spec["pass_criteria_locked"]["max_portfolio_drawdown_worse_than_index_pp"] == 5.0


def test_append_only_hash_chain_forbids_backfill_and_detects_tampering(tmp_path: Path):
    ledger = tmp_path / "l6_test_ledger.jsonl"
    now = datetime(2027, 1, 15, 18, 30, tzinfo=IST)

    # Backfill attempt (signal_date < today) MUST raise ValueError!
    with pytest.raises(ValueError, match="BACKFILL FORBIDDEN"):
        append_forward_event(
            event_type="SIGNAL_LOGGED",
            symbol="TCS",
            signal_date=date(2027, 1, 10),
            payload={"pat_yoy_pct": 30.0},
            ledger_path=ledger,
            now_ist=now,
        )

    # Same-day live signal appends cleanly and builds valid SHA-256 chain
    rec1 = append_forward_event(
        event_type="SIGNAL_LOGGED",
        symbol="TCS",
        signal_date=date(2027, 1, 15),
        payload={"pat_yoy_pct": 32.0, "rev_yoy_pct": 15.0, "day0_ret_pct": 4.2},
        ledger_path=ledger,
        now_ist=now,
    )
    assert rec1["seq"] == 1
    assert rec1["prev_sha256"] == "GENESIS"
    ok, cnt, _ = verify_ledger_hash_chain(ledger)
    assert ok is True and cnt == 1

    # Tampering with a logged line breaks chain verification!
    txt = ledger.read_text(encoding="utf-8").replace("32.0", "99.0")
    ledger.write_text(txt, encoding="utf-8")
    ok_bad, _, reason = verify_ledger_hash_chain(ledger)
    assert ok_bad is False
    assert "TAMPERED_RECORD" in reason


def test_forward_pass_criteria_evaluator():
    # 39 trades -> IN_PROGRESS (never lowers 40-trade floor!)
    res39 = evaluate_forward_pass_criteria(
        [{"post_tax_excess_vs_midsml400_pct": 5.0}] * 39,
        portfolio_max_dd_pct=-15.0,
        index_max_dd_pct=-15.0,
    )
    assert res39["verdict"] == "IN_PROGRESS_INSUFFICIENT_CLOSED_TRADES"

    # 40 trades where top 3 carried all returns -> ex-top-3 negative -> FAIL!
    skewed = [{"post_tax_excess_vs_midsml400_pct": 40.0}] * 3 + [{"post_tax_excess_vs_midsml400_pct": -0.5}] * 37
    res_skew = evaluate_forward_pass_criteria(skewed, portfolio_max_dd_pct=-15.0, index_max_dd_pct=-15.0)
    assert res_skew["verdict"] == "FAIL_PROSPECTIVE_FORWARD_GATE"

    # 40 trades positive ex-top-3 but DD 6pp worse than index -> FAIL!
    good = [{"post_tax_excess_vs_midsml400_pct": 2.0}] * 40
    res_dd = evaluate_forward_pass_criteria(good, portfolio_max_dd_pct=-26.0, index_max_dd_pct=-20.0)
    assert res_dd["verdict"] == "FAIL_PROSPECTIVE_FORWARD_GATE"

    # 40 trades positive ex-top-3 AND DD within 5pp -> PASS!
    res_ok = evaluate_forward_pass_criteria(good, portfolio_max_dd_pct=-24.5, index_max_dd_pct=-20.0)
    assert res_ok["verdict"] == "PASS_PROSPECTIVE_FORWARD_GATE"
