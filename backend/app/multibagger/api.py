"""Isolated FastAPI Router for Multibagger Lab (`/api/multibagger`).

STRICT GOVERNANCE:
- Isolated research profile: `NSE_MULTIBAGGER_5Y_RESEARCH`
- Zero live broker order routes.
- Zero changes to `SWING_CNC_1_TO_5_SESSIONS` or frozen v3.0 scoring/config.
"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import desc, select

from app.multibagger import MULTIBAGGER_PROFILE, MULTIBAGGER_VERSION
from app.multibagger.models import MbAuditRun
from app.multibagger.step1_service import (
    get_latest_step1_audit,
    run_step1_six_benchmark_audit,
)
from app.storage.database import SessionLocal

router = APIRouter()


@router.get("/step1/benchmarks")
def api_mb_get_step1_benchmarks() -> dict[str, Any]:
    """Return latest persisted Step 1 six-benchmark exact 5-year wealth audit."""
    with SessionLocal() as s:
        data = get_latest_step1_audit(s)
        if data is None:
            return {
                "profile_code": MULTIBAGGER_PROFILE,
                "version": MULTIBAGGER_VERSION,
                "status": "NOT_RUN",
                "benchmarks": [],
            }
        return data


@router.post("/step1/benchmarks/run")
def api_mb_run_step1_benchmarks(
    target_multiple: float = Query(default=5.0, ge=1.5, le=100.0),
) -> dict[str, Any]:
    """Run (or refresh) the Step 1 six-benchmark exact ₹1L wealth audit & append a new immutable audit run."""
    with SessionLocal() as s:
        return run_step1_six_benchmark_audit(s, target_multiple=target_multiple)


@router.get("/step1/benchmarks/export.csv")
def api_mb_export_step1_csv() -> StreamingResponse:
    """Export Step 1 six-benchmark exact 5-year cohorts to CSV."""
    with SessionLocal() as s:
        data = get_latest_step1_audit(s)
    if not data:
        raise HTTPException(status_code=404, detail="Step 1 benchmark audit has not been run yet.")

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "symbol", "isin", "legal_name", "listing_date", "cohort_type",
        "entry_date", "exit_date", "holding_years", "entry_price_actual", "exit_price_actual",
        "initial_whole_shares", "unused_cash_inr", "final_shares_after_ca",
        "cash_dividends_total_inr", "zerodha_charges_inr", "upstox_charges_inr",
        "price_only_ending_inr", "cash_div_ending_inr", "reinvested_tsr_ending_inr",
        "net_post_cost_zerodha_ending_inr", "net_post_cost_upstox_ending_inr",
        "terminal_wealth_multiple", "cagr_pct", "max_interim_drawdown_pct",
        "peak_wealth_multiple", "qualifies_terminal_5x", "path_5x_classification", "tax_basis_label",
    ])
    for b in data.get("benchmarks", []):
        ident = b.get("identity", {})
        for key in (
            "window_a_2021_to_2026_exact_5y",
            "window_b_trailing_exact_5y",
            "earlier_5y_oos_2016_to_2021",
            "info_only_2021_to_latest_non_5y",
        ):
            c = b.get(key) or {}
            if c.get("status_code") not in {"COMPLETE", "DELISTED_BEFORE_EXIT"}:
                continue
            writer.writerow([
                ident.get("symbol"), ident.get("isin"), ident.get("legal_name"), ident.get("listing_date"),
                c.get("cohort_type"), c.get("entry_date"), c.get("exit_date"), c.get("holding_years"),
                c.get("entry_price_actual"), c.get("exit_price_actual"),
                c.get("initial_whole_shares"), c.get("unused_cash_inr"), c.get("final_shares_after_ca"),
                c.get("cash_dividends_total_inr"),
                (c.get("entry_exit_costs_zerodha") or {}).get("total_charges_inr"),
                (c.get("entry_exit_costs_upstox") or {}).get("total_charges_inr"),
                c.get("price_only_ending_value_inr"), c.get("cash_div_ending_value_inr"),
                c.get("reinvested_tsr_ending_value_inr"),
                c.get("net_post_cost_zerodha_ending_inr"), c.get("net_post_cost_upstox_ending_inr"),
                c.get("terminal_wealth_multiple"), c.get("cagr_pct"), c.get("max_interim_drawdown_pct"),
                c.get("peak_wealth_multiple"), c.get("qualifies_terminal_5x"),
                c.get("path_5x_classification"), c.get("tax_basis_label"),
            ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="multibagger_step1_benchmarks.csv"'},
    )


@router.get("/runs")
def api_mb_list_runs() -> dict[str, Any]:
    """List append-only Multibagger Lab audit runs."""
    with SessionLocal() as s:
        rows = s.scalars(select(MbAuditRun).order_by(desc(MbAuditRun.created_at)).limit(30)).all()
        return {
            "profile_code": MULTIBAGGER_PROFILE,
            "runs": [
                {
                    "run_id": r.run_id,
                    "step_code": r.step_code,
                    "as_of_date": r.as_of_date.isoformat(),
                    "companies_audited": r.companies_audited,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ],
        }
