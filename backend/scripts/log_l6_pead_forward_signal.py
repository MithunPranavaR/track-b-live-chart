"""Append-Only, Hash-Chained Paper Signal Logger & Quarterly Reviewer for Locked `L6_EARNINGS_DRIFT_PEAD` Forward Test.

STRICT GOVERNANCE:
- Reads immutable locked spec from `backend/config/l6_pead_forward_spec_2026_12_29.yaml`.
- NEVER backfills historical signals (rejects `signal_date < today_ist` in live append mode!).
- NEVER deletes or edits prior rows (append-only JSONL with SHA-256 prev_hash chain!).
- ZERO live broker orders (paper-only logging & quarterly evaluation against Nifty MidSmallcap 400 TRI).
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = REPO_ROOT / "backend" / "config" / "l6_pead_forward_spec_2026_12_29.yaml"
DEFAULT_LEDGER_PATH = REPO_ROOT / "artifacts" / "evolution" / "l6_pead_forward_ledger.jsonl"
IST = timezone(timedelta(hours=5, minutes=30))


def compute_spec_sha256(spec_path: Path = SPEC_PATH) -> str:
    return hashlib.sha256(spec_path.read_bytes()).hexdigest()


def load_locked_spec(spec_path: Path = SPEC_PATH) -> tuple[dict[str, Any], str]:
    raw = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    return raw, compute_spec_sha256(spec_path)


def verify_ledger_hash_chain(ledger_path: Path = DEFAULT_LEDGER_PATH) -> tuple[bool, int, str]:
    """Verify unbroken SHA-256 append-only hash chain across every logged record."""
    if not ledger_path.exists():
        return True, 0, "GENESIS"
    prev_hash = "GENESIS"
    count = 0
    for line_no, line in enumerate(ledger_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        rec = json.loads(line)
        recorded_hash = rec.get("record_sha256")
        if rec.get("prev_sha256") != prev_hash:
            return False, count, f"BROKEN_PREV_HASH_AT_LINE_{line_no}"
        payload = {k: v for k, v in rec.items() if k != "record_sha256"}
        expected = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        if recorded_hash != expected:
            return False, count, f"TAMPERED_RECORD_AT_LINE_{line_no}"
        prev_hash = recorded_hash
        count += 1
    return True, count, prev_hash


def append_forward_event(
    *,
    event_type: str,
    symbol: str,
    signal_date: date,
    payload: dict[str, Any],
    ledger_path: Path = DEFAULT_LEDGER_PATH,
    spec_path: Path = SPEC_PATH,
    now_ist: datetime | None = None,
) -> dict[str, Any]:
    """Append a strictly dated, non-backfilled signal or paper fill event to the hash-chained ledger."""
    if event_type not in ("SIGNAL_LOGGED", "PAPER_ENTRY_FILL", "PAPER_EXIT_CLOSE", "QUARTERLY_REVIEW"):
        raise ValueError(f"Unsupported event_type: {event_type}")

    ts_ist = now_ist or datetime.now(IST)
    today_ist = ts_ist.date()

    # Enforce NO BACKFILL rule on live SIGNAL_LOGGED events!
    if event_type == "SIGNAL_LOGGED" and signal_date < today_ist:
        raise ValueError(
            f"BACKFILL FORBIDDEN: signal_date={signal_date.isoformat()} is earlier than today_ist={today_ist.isoformat()}. "
            "Signals must be logged on the day they appear."
        )

    ok, n_existing, prev_hash = verify_ledger_hash_chain(ledger_path)
    if not ok:
        raise RuntimeError(f"LEDGER INTEGRITY FAILURE: {prev_hash}")

    spec, spec_hash = load_locked_spec(spec_path)
    record: dict[str, Any] = {
        "seq": n_existing + 1,
        "spec_id": spec["spec_id"],
        "spec_sha256": spec_hash,
        "logged_at_ist": ts_ist.isoformat(),
        "event_type": event_type,
        "symbol": symbol.upper().strip(),
        "signal_date": signal_date.isoformat(),
        "prev_sha256": prev_hash,
        "payload": payload,
    }
    record["record_sha256"] = hashlib.sha256(
        json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
    return record


def evaluate_forward_pass_criteria(
    closed_trades: list[dict[str, Any]],
    *,
    portfolio_max_dd_pct: float,
    index_max_dd_pct: float,
    spec_path: Path = SPEC_PATH,
) -> dict[str, Any]:
    """Evaluate exact locked PASS criteria:
    1. >= 40 closed trades
    2. Average post-cost/tax excess return vs MidSmallcap 400 TRI > 0 AFTER removing the best 3 trades
    3. Portfolio max drawdown no more than 5.0 pp worse than index max drawdown
    """
    spec, spec_hash = load_locked_spec(spec_path)
    pc = spec["pass_criteria_locked"]
    n = len(closed_trades)
    excesses = [float(t["post_tax_excess_vs_midsml400_pct"]) for t in closed_trades]
    mean_exc = round(float(np.mean(excesses)), 4) if excesses else None
    ex_top3 = sorted(excesses)[:-3] if n > 3 else []
    ex_top3_mean = round(float(np.mean(ex_top3)), 4) if ex_top3 else None
    dd_diff = round(float(portfolio_max_dd_pct) - float(index_max_dd_pct), 2)

    c_trades = n >= int(pc["min_closed_trades"])
    c_ex3 = bool(ex_top3_mean is not None and ex_top3_mean > 0.0)
    c_dd = bool(dd_diff >= -float(pc["max_portfolio_drawdown_worse_than_index_pp"]))

    if not c_trades:
        verdict = "IN_PROGRESS_INSUFFICIENT_CLOSED_TRADES"
    elif c_ex3 and c_dd:
        verdict = "PASS_PROSPECTIVE_FORWARD_GATE"
    else:
        verdict = "FAIL_PROSPECTIVE_FORWARD_GATE"

    return {
        "spec_id": spec["spec_id"],
        "spec_sha256": spec_hash,
        "closed_trades": n,
        "min_closed_trades_required": int(pc["min_closed_trades"]),
        "mean_post_tax_excess_vs_midsml400_pct": mean_exc,
        "ex_top3_mean_excess_pct": ex_top3_mean,
        "portfolio_max_dd_pct": portfolio_max_dd_pct,
        "index_max_dd_pct": index_max_dd_pct,
        "dd_diff_vs_index_pp": dd_diff,
        "checks": {"min_40_trades": c_trades, "ex_top3_excess_gt_0": c_ex3, "dd_within_5pp_of_index": c_dd},
        "verdict": verdict,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Locked L6_EARNINGS_DRIFT_PEAD Append-Only Forward Signal Logger")
    ap.add_argument("--verify", action="store_true", help="Verify spec SHA-256 and ledger hash chain")
    args = ap.parse_args()
    spec, sha = load_locked_spec()
    ok, cnt, head = verify_ledger_hash_chain()
    print(json.dumps({
        "spec_id": spec["spec_id"],
        "spec_sha256": sha,
        "ledger_path": str(DEFAULT_LEDGER_PATH),
        "chain_valid": ok,
        "records_logged": cnt,
        "chain_head": head,
    }, indent=2))


if __name__ == "__main__":
    main()
