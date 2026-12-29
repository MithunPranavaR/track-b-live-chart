"""Append-Only, Hash-Chained Paper Signal Logger, Independent Chain Anchorer & Quarterly Reviewer
for Locked `L6_EARNINGS_DRIFT_PEAD` Forward Test.

Display Name: L6 — Earnings Growth and Post-Announcement Drift (PEAD-inspired)
Machine ID:   L6_EARNINGS_DRIFT_PEAD (unchanged)

STRICT GOVERNANCE:
- Reads immutable locked spec from `backend/config/l6_pead_forward_spec_2026_12_29.yaml`
  and asserts exact SHA-256 digest `4ed19c26a1d8ad696879752535192d05041c960ba1d5b94f06d9572dc58f9936`.
- NEVER backfills historical signals (`lag > 3 calendar days` strictly forbidden on live ledger;
  matches spec 3-calendar-day weekend/holiday/outage catch-up ceiling).
- NEVER permits future-dated signals (`signal_date > today_ist` strictly forbidden)
  or filings not yet publicly disseminated (`dissemination_ts_ist > now_ist` strictly forbidden).
- NEVER deletes or edits prior rows (append-only JSONL with unbroken SHA-256 `prev_sha256` chain).
- Idempotent across restarts via deterministic `dedup_key` checking.
- Anchors daily chain head outside the mutable ledger (separate repo anchor + out-of-repo user anchor).
- ZERO live broker orders (paper-only logging & quarterly evaluation against Nifty MidSmallcap 400 TRI).
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from app.strategy_evolution.l6_pead_engine import (
    DISPLAY_STRATEGY_NAME,
    LOCKED_SPEC_EXPECTED_SHA256,
    MACHINE_STRATEGY_ID,
    TAX_LEGAL_PROVISION_LABEL,
    assert_no_unrealizable_in_closed_trades,
    compute_portfolio_nav_and_drawdown_with_unrealizable_sensitivity,
)
from app.strategy_evolution.scorecard_audit import audit_independent_episodes

LOCKING_COMMIT_SHA = "2907ed49036cadbc92825a2c68180d4a1994eb21"

REPO_ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = REPO_ROOT / "backend" / "config" / "l6_pead_forward_spec_2026_12_29.yaml"
DEFAULT_LEDGER_PATH = REPO_ROOT / "artifacts" / "evolution" / "l6_pead_forward_ledger.jsonl"
DEFAULT_REPO_ANCHOR_PATH = REPO_ROOT / "backend" / "config" / "l6_anchors" / "l6_chain_anchors.jsonl"
DEFAULT_EXTERNAL_ANCHOR_PATH = Path.home() / ".marketlab_anchors" / "l6_pead_chain_anchors.jsonl"
IST = timezone(timedelta(hours=5, minutes=30))

MAX_LIVE_SIGNAL_LAG_CALENDAR_DAYS = 3

ALLOWED_EVENT_TYPES: frozenset[str] = frozenset({
    "SIGNAL_LOGGED",
    "SIGNAL_REJECTED",
    "FILING_AMENDMENT_OBSERVED",
    "PAPER_ENTRY_FILL",
    "PAPER_ENTRY_UNFILLED",
    "PAPER_EXIT_CLOSE",
    "CORPORATE_ACTION_SETTLEMENT",
    "UNREALIZABLE_POSITION_MARKED",
    "QUARTERLY_REVIEW",
})


def compute_spec_sha256(spec_path: Path = SPEC_PATH) -> str:
    return hashlib.sha256(spec_path.read_bytes()).hexdigest()


def load_locked_spec(
    spec_path: Path = SPEC_PATH,
    *,
    enforce_expected_sha256: bool = True,
) -> tuple[dict[str, Any], str]:
    raw = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    sha = compute_spec_sha256(spec_path)
    if enforce_expected_sha256 and spec_path.resolve() == SPEC_PATH.resolve():
        if sha != LOCKED_SPEC_EXPECTED_SHA256:
            raise RuntimeError(
                f"LOCKED SPEC TAMPER/MISMATCH DETECTED! Expected SHA-256 {LOCKED_SPEC_EXPECTED_SHA256}, "
                f"found {sha}. Any edit invalidates this forward test and requires a new pre-registered spec."
            )
    return raw, sha


def read_ledger_records(ledger_path: Path = DEFAULT_LEDGER_PATH) -> list[dict[str, Any]]:
    if not ledger_path.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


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
        expected = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        if recorded_hash != expected:
            return False, count, f"TAMPERED_RECORD_AT_LINE_{line_no}"
        prev_hash = recorded_hash
        count += 1
    return True, count, prev_hash


def _find_existing_by_dedup_key(ledger_path: Path, dedup_key: str) -> dict[str, Any] | None:
    if not dedup_key or not ledger_path.exists():
        return None
    for rec in read_ledger_records(ledger_path):
        if rec.get("dedup_key") == dedup_key:
            return rec
    return None


def append_forward_event(
    *,
    event_type: str,
    symbol: str,
    signal_date: date,
    payload: dict[str, Any],
    ledger_path: Path = DEFAULT_LEDGER_PATH,
    spec_path: Path = SPEC_PATH,
    now_ist: datetime | None = None,
    dissemination_ts_ist: datetime | None = None,
    dedup_key: str | None = None,
    max_lag_calendar_days: int = MAX_LIVE_SIGNAL_LAG_CALENDAR_DAYS,
    strict_same_session: bool = False,
    allow_historical_scratch_replay: bool = False,
) -> dict[str, Any]:
    """Append a strictly dated, non-backfilled, non-future-dated, idempotent event to the hash-chained ledger."""
    if event_type not in ALLOWED_EVENT_TYPES:
        raise ValueError(f"Unsupported event_type: {event_type}")

    # Hard-forbid historical scratch replay on the real production ledger!
    if allow_historical_scratch_replay and ledger_path.resolve() == DEFAULT_LEDGER_PATH.resolve():
        raise ValueError("PRODUCTION LEDGER GUARD: allow_historical_scratch_replay is strictly forbidden on production ledger!")

    ts_ist = now_ist or datetime.now(IST)
    if ts_ist.tzinfo is None:
        ts_ist = ts_ist.replace(tzinfo=IST)
    else:
        ts_ist = ts_ist.astimezone(IST)
    today_ist = ts_ist.date()

    # Enforce strict temporal integrity on live signal events (NO future dates, NO unpublished filings, NO backfill > 3d!)
    if not allow_historical_scratch_replay and event_type in ("SIGNAL_LOGGED", "SIGNAL_REJECTED", "FILING_AMENDMENT_OBSERVED"):
        if signal_date > today_ist:
            raise ValueError(
                f"FUTURE DATE FORBIDDEN: signal_date={signal_date.isoformat()} is after today_ist={today_ist.isoformat()}. "
                "Future-dated signals cannot be entered into the prospective ledger."
            )
        lag_days = (today_ist - signal_date).days
        allowed_lag = 0 if strict_same_session else max(0, min(int(max_lag_calendar_days), MAX_LIVE_SIGNAL_LAG_CALENDAR_DAYS))
        if lag_days > allowed_lag:
            raise ValueError(
                f"BACKFILL FORBIDDEN: signal_date={signal_date.isoformat()} is {lag_days} calendar days older than "
                f"today_ist={today_ist.isoformat()} (max allowed lag={allowed_lag} days). "
                "Historical signals cannot be backfilled into the prospective ledger."
            )
        if dissemination_ts_ist is not None:
            dts = dissemination_ts_ist.replace(tzinfo=IST) if dissemination_ts_ist.tzinfo is None else dissemination_ts_ist.astimezone(IST)
            if dts > ts_ist:
                raise ValueError(
                    f"UNPUBLISHED FILING FORBIDDEN: dissemination_ts_ist={dts.isoformat()} is after current time "
                    f"now_ist={ts_ist.isoformat()}. Filing must already be publicly disseminated."
                )

    ok, n_existing, prev_hash = verify_ledger_hash_chain(ledger_path)
    if not ok:
        raise RuntimeError(f"LEDGER INTEGRITY FAILURE: {prev_hash}")

    # Idempotency guard: survive restarts with ZERO duplicate entries!
    effective_dedup = dedup_key or f"{event_type}:{signal_date.isoformat()}:{symbol.upper().strip()}:{payload.get('filing_id') or payload.get('trade_id') or ''}"
    existing = _find_existing_by_dedup_key(ledger_path, effective_dedup)
    if existing is not None:
        return existing

    spec, spec_hash = load_locked_spec(spec_path)
    lag_recorded = (today_ist - signal_date).days if not allow_historical_scratch_replay else 0
    record: dict[str, Any] = {
        "seq": n_existing + 1,
        "spec_id": spec["spec_id"],
        "spec_sha256": spec_hash,
        "strategy_id": MACHINE_STRATEGY_ID,
        "display_name": DISPLAY_STRATEGY_NAME,
        "logged_at_ist": ts_ist.isoformat(),
        "event_type": event_type,
        "symbol": symbol.upper().strip(),
        "signal_date": signal_date.isoformat(),
        "lag_calendar_days": lag_recorded,
        "dedup_key": effective_dedup,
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


def write_chain_head_anchor(
    *,
    session_date: date,
    ledger_path: Path = DEFAULT_LEDGER_PATH,
    spec_path: Path = SPEC_PATH,
    anchor_paths: list[Path] | None = None,
    now_ist: datetime | None = None,
) -> dict[str, Any]:
    """Write a hash-chained local daily chain-head anchor outside the mutable ledger (including 0-signal days).

    IMPORTANT DISCLOSURE: Anchors stored on the same machine provide LOCAL tamper evidence only,
    NOT independent external immutability. Use `--export-external-anchor-bundle` to anchor externally.
    """
    ok, cnt, head = verify_ledger_hash_chain(ledger_path)
    if not ok:
        raise RuntimeError(f"Cannot anchor broken ledger chain: {head}")
    spec, spec_hash = load_locked_spec(spec_path)
    ts_ist = now_ist or datetime.now(IST)
    targets = anchor_paths if anchor_paths is not None else [DEFAULT_REPO_ANCHOR_PATH, DEFAULT_EXTERNAL_ANCHOR_PATH]

    written_to: list[str] = []
    last_anchor_written: dict[str, Any] = {}
    ledger_file_hash = hashlib.sha256(ledger_path.read_bytes()).hexdigest() if ledger_path.exists() else "EMPTY_GENESIS"

    for ap in targets:
        try:
            ap.parent.mkdir(parents=True, exist_ok=True)
            prev_anc_hash = "ANCHOR_GENESIS"
            anc_seq = 1
            if ap.exists():
                lines = [ln for ln in ap.read_text(encoding="utf-8").splitlines() if ln.strip()]
                if lines:
                    last_rec = json.loads(lines[-1])
                    prev_anc_hash = str(last_rec.get("anchor_sha256") or "ANCHOR_GENESIS")
                    anc_seq = len(lines) + 1
            anchor_core = {
                "anchor_seq": anc_seq,
                "anchor_scope": "LOCAL_TAMPER_EVIDENCE_ONLY_NOT_EXTERNAL_IMMUTABLE",
                "anchor_date_ist": session_date.isoformat(),
                "anchored_at_ist": ts_ist.isoformat(),
                "spec_id": spec["spec_id"],
                "spec_sha256": spec_hash,
                "locking_commit_sha": LOCKING_COMMIT_SHA,
                "ledger_records": cnt,
                "ledger_chain_head": head,
                "ledger_file_sha256": ledger_file_hash,
                "prev_anchor_sha256": prev_anc_hash,
            }
            anchor_core["anchor_sha256"] = hashlib.sha256(
                json.dumps(anchor_core, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            with ap.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(anchor_core, sort_keys=True) + "\n")
            written_to.append(str(ap))
            last_anchor_written = anchor_core
        except OSError:
            continue
    return {**last_anchor_written, "written_anchor_paths": written_to}


def export_external_anchor_bundle(
    *,
    ledger_path: Path = DEFAULT_LEDGER_PATH,
    spec_path: Path = SPEC_PATH,
    now_ist: datetime | None = None,
) -> dict[str, Any]:
    """Produce a compact read-only attestation bundle for user-configured external timestamping (Git/WORM/TSA)."""
    ok, cnt, head = verify_ledger_hash_chain(ledger_path)
    if not ok:
        raise RuntimeError(f"Cannot export anchor bundle for broken ledger chain: {head}")
    spec, spec_hash = load_locked_spec(spec_path)
    ts_ist = now_ist or datetime.now(IST)
    bundle = {
        "attestation_version": "L6_EXTERNAL_ANCHOR_V1",
        "exported_at_ist": ts_ist.isoformat(),
        "spec_id": spec["spec_id"],
        "spec_sha256": spec_hash,
        "locking_commit_sha": LOCKING_COMMIT_SHA,
        "ledger_records": cnt,
        "ledger_chain_head": head,
        "ledger_file_sha256": hashlib.sha256(ledger_path.read_bytes()).hexdigest() if ledger_path.exists() else "EMPTY_GENESIS",
    }
    bundle["bundle_sha256"] = hashlib.sha256(
        json.dumps(bundle, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return bundle


def verify_anchors_against_ledger(
    *,
    ledger_path: Path = DEFAULT_LEDGER_PATH,
    anchor_path: Path = DEFAULT_REPO_ANCHOR_PATH,
) -> dict[str, Any]:
    """Verify anchor chain continuity AND strict consistency of current ledger against every anchored chain head."""
    ok, cnt, head = verify_ledger_hash_chain(ledger_path)
    if not ok:
        return {"valid": False, "reason": f"LEDGER_CHAIN_BROKEN:{head}", "anchors_checked": 0}
    if not anchor_path.exists():
        return {"valid": True, "reason": "NO_ANCHORS_YET", "anchors_checked": 0, "current_head": head}

    ledger_recs = read_ledger_records(ledger_path)
    seq_to_hash = {int(r["seq"]): str(r["record_sha256"]) for r in ledger_recs}
    anchors = [json.loads(ln) for ln in anchor_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    expected_prev_anc = "ANCHOR_GENESIS"
    for idx, anc in enumerate(anchors, 1):
        # Verify anchor self-hash
        core = {k: v for k, v in anc.items() if k != "anchor_sha256"}
        exp = hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        if anc.get("anchor_sha256") != exp:
            return {"valid": False, "reason": f"TAMPERED_ANCHOR_LINE_{idx}", "anchors_checked": idx}
        if "prev_anchor_sha256" in anc and anc["prev_anchor_sha256"] != expected_prev_anc:
            return {"valid": False, "reason": f"BROKEN_ANCHOR_CHAIN_LINE_{idx}", "anchors_checked": idx}
        expected_prev_anc = str(anc["anchor_sha256"])

        a_cnt = int(anc["ledger_records"])
        a_head = str(anc["ledger_chain_head"])
        if a_cnt == 0:
            if a_head != "GENESIS":
                return {"valid": False, "reason": f"INVALID_GENESIS_ANCHOR_LINE_{idx}", "anchors_checked": idx}
            continue
        if a_cnt > cnt:
            return {"valid": False, "reason": f"LEDGER_TRUNCATED_BELOW_ANCHOR_SEQ_{a_cnt}_CURRENT_{cnt}", "anchors_checked": idx}
        if seq_to_hash.get(a_cnt) != a_head:
            return {"valid": False, "reason": f"HISTORICAL_REWRITE_DETECTED_AT_SEQ_{a_cnt}", "anchors_checked": idx}

    return {"valid": True, "reason": "ALL_ANCHORS_RECONCILED", "anchors_checked": len(anchors), "current_head": head}


def evaluate_forward_pass_criteria(
    closed_trades: list[dict[str, Any]],
    *,
    portfolio_max_dd_pct: float,
    index_max_dd_pct: float,
    all_signals_evaluated: list[dict[str, Any]] | None = None,
    unresolved_positions: list[dict[str, Any]] | None = None,
    unrealizable_sensitivity_report: dict[str, Any] | None = None,
    cumulative_portfolio_return_pct: float | None = None,
    cumulative_ms400_tri_return_pct: float | None = None,
    spec_path: Path = SPEC_PATH,
) -> dict[str, Any]:
    """Evaluate EXACT locked 3-condition PASS criteria PLUS non-gating statistical diagnostics.

    Locked PASS criteria (NEVER modified):
      1. >= 40 closed trades (strictly excludes UNREALIZABLE_POSITION records!)
      2. Average post-cost/tax excess return vs MidSmallcap 400 TRI > 0 AFTER removing the best 3 trades
      3. Portfolio max drawdown no more than 5.0 pp worse than index max drawdown
    """
    assert_no_unrealizable_in_closed_trades(closed_trades)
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

    # Non-gating statistical diagnostics (Item 7: never treat 40 trades as 40 independent observations automatically!)
    symbols = [str(t.get("symbol") or "UNKNOWN").upper() for t in closed_trades]
    sym_counts = Counter(symbols)
    quarters = {str(t.get("period_end_date") or "") for t in closed_trades if t.get("period_end_date")}
    seasons: set[str] = set()
    entry_dates: list[date] = []
    sectors = Counter(str(t.get("sector") or "UNCLASSIFIED") for t in closed_trades)
    for t in closed_trades:
        ed_raw = t.get("entry_date") or t.get("signal_date")
        if ed_raw:
            d_ed = date.fromisoformat(str(ed_raw)[:10])
            entry_dates.append(d_ed)
            q_num = ((d_ed.month - 1) // 3) + 1
            seasons.add(f"{d_ed.year}-Q{q_num}")

    ep_audit = None
    if entry_dates and len(entry_dates) == n:
        ep_audit = audit_independent_episodes(
            dates=entry_dates,
            symbols=symbols,
            returns_pct=excesses,
            gap_days=60,
        )

    tot_excess_sum = float(np.sum(excesses)) if excesses else 0.0
    top3_sum = float(np.sum(sorted(excesses)[-3:])) if n >= 3 else tot_excess_sum
    top3_contrib_pct = round((top3_sum / tot_excess_sum) * 100.0, 2) if abs(tot_excess_sum) > 1e-6 else None

    total_qual = len(all_signals_evaluated) if all_signals_evaluated is not None else None
    cap_rej = (
        sum(1 for s in all_signals_evaluated if s.get("rejection_reason") == "CAPACITY_FULL_10_SLOTS")
        if all_signals_evaluated is not None
        else None
    )
    cap_rej_rate = round((cap_rej / total_qual) * 100.0, 2) if (total_qual and cap_rej is not None) else None

    diagnostics = {
        "display_strategy_name": DISPLAY_STRATEGY_NAME,
        "independence_warning": (
            "40 closed trade records are NOT automatically 40 independent statistical observations "
            "because earnings-season entries cluster in time and market regime. Always inspect Kish N_eff "
            "and independent 60-session market episodes alongside the locked 3-condition PASS gate."
        ),
        "unique_companies": len(set(s for s in symbols if s != "UNKNOWN")),
        "unique_fiscal_quarters": len(quarters),
        "unique_earnings_seasons": len(seasons),
        "independent_market_episodes": ep_audit["effective_independent_blocks"] if ep_audit else None,
        "effective_sample_size_kish_neff": ep_audit["effective_sample_size_kish_neff"] if ep_audit else None,
        "top_3_contribution_pct_of_total_excess": top3_contrib_pct,
        "max_single_stock_trade_share_pct": round((max(sym_counts.values()) / n) * 100.0, 2) if (n > 0 and sym_counts) else None,
        "sector_exposure_pct": {k: round((v / n) * 100.0, 2) for k, v in sectors.most_common()} if n > 0 else {},
        "total_qualifying_signals_logged": total_qual,
        "capacity_rejected_signals": cap_rej,
        "signal_rejection_rate_due_to_capacity_pct": cap_rej_rate,
        "cumulative_portfolio_return_pct": cumulative_portfolio_return_pct,
        "cumulative_ms400_tri_return_pct": cumulative_ms400_tri_return_pct,
        "unresolved_unrealizable_positions_count": len(unresolved_positions or []),
        "unrealizable_valuation_sensitivity": unrealizable_sensitivity_report,
        "tax_methodology_label": TAX_LEGAL_PROVISION_LABEL,
    }

    return {
        "spec_id": spec["spec_id"],
        "spec_sha256": spec_hash,
        "display_name": DISPLAY_STRATEGY_NAME,
        "closed_trades": n,
        "min_closed_trades_required": int(pc["min_closed_trades"]),
        "mean_post_tax_excess_vs_midsml400_pct": mean_exc,
        "ex_top3_mean_excess_pct": ex_top3_mean,
        "portfolio_max_dd_pct": portfolio_max_dd_pct,
        "index_max_dd_pct": index_max_dd_pct,
        "dd_diff_vs_index_pp": dd_diff,
        "checks": {
            "min_40_trades": c_trades,
            "ex_top3_excess_gt_0": c_ex3,
            "dd_within_5pp_of_index": c_dd,
        },
        "verdict": verdict,
        "non_gating_diagnostics": diagnostics,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Locked L6_EARNINGS_DRIFT_PEAD Append-Only Forward Signal Logger")
    ap.add_argument("--verify", action="store_true", help="Verify spec SHA-256, ledger hash chain, and local anchors")
    ap.add_argument("--export-external-anchor-bundle", action="store_true", help="Export compact JSON attestation bundle for external user-configured timestamping")
    args = ap.parse_args()
    if args.export_external_anchor_bundle:
        print(json.dumps(export_external_anchor_bundle(), indent=2))
        return
    spec, sha = load_locked_spec()
    ok, cnt, head = verify_ledger_hash_chain()
    anc = verify_anchors_against_ledger()
    print(json.dumps({
        "spec_id": spec["spec_id"],
        "display_name": DISPLAY_STRATEGY_NAME,
        "spec_sha256": sha,
        "spec_matches_expected_locked_hash": sha == LOCKED_SPEC_EXPECTED_SHA256,
        "locking_commit_sha": LOCKING_COMMIT_SHA,
        "ledger_path": str(DEFAULT_LEDGER_PATH),
        "chain_valid": ok,
        "records_logged": cnt,
        "chain_head": head,
        "local_anchor_verification": anc,
        "external_anchoring_note": "Local anchor files detect local ledger rewrites only; run --export-external-anchor-bundle and push to your external Git/WORM destination for independent timestamping.",
    }, indent=2))


if __name__ == "__main__":
    main()
