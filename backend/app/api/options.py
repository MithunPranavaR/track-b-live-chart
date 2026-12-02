"""FastAPI Router for Market Lab — Options Lab (`/api/options`)."""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Response

from app.schemas.options import (
    OptionBacktestConfigIn,
    OptionCompareRequestIn,
    OptionDataFetchIn,
)
from app.services.options.backtester import run_options_backtest
from app.services.options.cost_model import (
    calculate_options_trading_costs_breakdown,
    get_historical_options_tax_rates,
)
from app.services.options.provider import (
    SUPPORTED_UNDERLYINGS,
    get_options_provider,
)
from app.storage.database import (
    get_cached_candles,
    get_cached_option_contracts,
    get_option_backtest_run_by_id,
    get_options_coverage_summary,
    list_option_backtest_runs,
    list_option_data_jobs,
)

router = APIRouter()


@router.get("/underlyings")
def list_options_underlyings() -> dict[str, Any]:
    provider = get_options_provider()
    coverage = get_options_coverage_summary("NSE_INDEX|Nifty 50")
    return {
        "underlyings": SUPPORTED_UNDERLYINGS,
        "upstox_token_configured": provider.has_token,
        "coverage_summary": coverage,
    }


@router.get("/expiries")
def get_options_expiries(
    underlying_key: str = Query("NSE_INDEX|Nifty 50"),
) -> dict[str, Any]:
    provider = get_options_provider()
    return provider.fetch_expiries(underlying_key)


@router.get("/contracts")
def get_options_contracts(
    underlying_key: str = Query("NSE_INDEX|Nifty 50"),
    expiry_date: str | None = Query(None),
    option_type: str | None = Query(None),
    force_refresh: bool = Query(False),
) -> dict[str, Any]:
    provider = get_options_provider()
    res = provider.fetch_option_contracts(underlying_key, expiry_date=expiry_date, force_refresh=force_refresh)
    contracts = res.get("contracts") or []
    if option_type in ("CE", "PE"):
        contracts = [c for c in contracts if c.get("instrument_type") == option_type]
    return {
        **res,
        "count": len(contracts),
        "contracts": contracts,
    }


@router.get("/expired-contracts")
def get_expired_options_contracts(
    underlying_key: str = Query("NSE_INDEX|Nifty 50"),
    expiry_date: str = Query(..., description="Historical expiry date in YYYY-MM-DD format"),
) -> dict[str, Any]:
    provider = get_options_provider()
    return provider.fetch_expired_option_contracts(underlying_key, expiry_date)


@router.get("/chain")
def get_live_option_chain(
    underlying_key: str = Query("NSE_INDEX|Nifty 50"),
    expiry_date: str | None = Query(None),
) -> dict[str, Any]:
    provider = get_options_provider()
    return provider.fetch_option_chain(underlying_key, expiry_date=expiry_date)


@router.get("/history")
def get_option_contract_history(
    instrument_key: str = Query(..., description="Option contract instrument key, e.g. NSE_FO|45320"),
    interval: str = Query("5m"),
    start_date: date = Query(default=date(2026, 10, 15)),
    end_date: date = Query(default=date(2026, 11, 13)),
    force_refresh: bool = Query(False),
) -> dict[str, Any]:
    provider = get_options_provider()
    return provider.fetch_option_contract_candles(
        instrument_key,
        interval,
        start_date,
        end_date,
        force_refresh=force_refresh,
    )


@router.get("/charges-preview")
def get_options_charges_preview(
    entry_premium: float = Query(150.0, gt=0),
    exit_premium: float = Query(210.0, ge=0),
    quantity: int = Query(65, gt=0),
    session_date: date = Query(default=date(2026, 11, 13)),
    instrument_token: str | None = Query(None),
) -> dict[str, Any]:
    historical_breakdown = calculate_options_trading_costs_breakdown(
        entry_premium=entry_premium,
        exit_premium=exit_premium,
        quantity=quantity,
        session_date=session_date,
    )
    live_brokerage = None
    if instrument_token:
        provider = get_options_provider()
        live_brokerage = provider.fetch_live_brokerage_estimate(
            instrument_token=instrument_token,
            quantity=quantity,
            price=entry_premium,
            transaction_type="BUY",
        )
    return {
        "effective_schedule": get_historical_options_tax_rates(session_date),
        "historical_cost_breakdown": historical_breakdown,
        "live_upstox_brokerage_reference": live_brokerage,
    }


@router.get("/data/coverage")
def get_options_data_coverage(
    underlying_key: str = Query("NSE_INDEX|Nifty 50"),
) -> dict[str, Any]:
    provider = get_options_provider()
    expiries_info = provider.fetch_expiries(underlying_key)
    summary = get_options_coverage_summary(underlying_key)
    jobs = list_option_data_jobs(limit=25)
    return {
        "underlying_key": underlying_key,
        "upstox_token_configured": provider.has_token,
        "upstox_plus_entitled": expiries_info.get("upstox_plus_entitled", False),
        "upstox_plus_status": expiries_info.get("upstox_plus_status"),
        "upstox_plus_message": expiries_info.get("upstox_plus_message"),
        "active_expiries": expiries_info.get("active_expiries", []),
        "expired_expiries": expiries_info.get("expired_expiries", []),
        "summary": summary,
        "coverage": summary,
        "expiries": expiries_info,
        "recent_jobs": jobs,
        "jobs": jobs,
    }


@router.post("/data/fetch")
def trigger_options_data_fetch(payload: OptionDataFetchIn) -> dict[str, Any]:
    provider = get_options_provider()
    c_res = provider.fetch_option_contracts(payload.underlying_key, expiry_date=payload.expiry_date, force_refresh=True)
    contracts = c_res.get("contracts") or []

    target_keys = payload.instrument_keys or []
    if not target_keys and payload.expiry_date:
        # Select ATM neighborhood strikes (around middle of strike chain) to avoid unbounded API bursts
        exp_contracts = [c for c in contracts if c.get("expiry") == payload.expiry_date]
        exp_contracts.sort(key=lambda c: float(c.get("strike_price") or 0))
        mid = len(exp_contracts) // 2
        neighborhood = exp_contracts[max(0, mid - 6) : min(len(exp_contracts), mid + 6)]
        target_keys = [c["instrument_key"] for c in neighborhood]

    fetched_candles = 0
    for ik in target_keys[:16]:
        h_res = provider.fetch_option_contract_candles(
            ik,
            payload.interval,
            payload.start_date,
            payload.end_date,
            force_refresh=True,
        )
        fetched_candles += int(h_res.get("count") or 0)

    return {
        "status": "completed",
        "contracts_synced": len(contracts),
        "contracts_candles_fetched": len(target_keys[:16]),
        "total_candles_stored": fetched_candles,
        "coverage": get_options_coverage_summary(payload.underlying_key),
    }


@router.post("/backtests/run")
def run_options_backtest_endpoint(payload: OptionBacktestConfigIn) -> dict[str, Any]:
    return run_options_backtest(payload, persist=True)


@router.get("/backtests")
def list_saved_options_backtests(
    limit: int = Query(50, ge=1, le=200),
    strategy_id: str | None = Query(None),
) -> dict[str, Any]:
    runs = list_option_backtest_runs(limit=limit)
    if strategy_id:
        runs = [r for r in runs if r.get("strategy_id") == strategy_id]
    return {"count": len(runs), "runs": runs}


@router.get("/backtests/{run_id}")
def get_saved_options_backtest(run_id: str) -> dict[str, Any]:
    run = get_option_backtest_run_by_id(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Option backtest run {run_id} not found.")
    if not run.get("underlying_candles"):
        try:
            from app.services.market_data import get_historical_candles
            u_key = str(run.get("underlying_key") or "NSE_INDEX|Nifty 50")
            sig_tf = str(run.get("signal_timeframe") or "5m")
            s_date = date.fromisoformat(str(run.get("start_date"))[:10])
            e_date = date.fromisoformat(str(run.get("end_date"))[:10])
            candles, _ = get_historical_candles(u_key, sig_tf, s_date, e_date)
            run["underlying_candles"] = candles or get_cached_candles(u_key, sig_tf, s_date, e_date)
        except Exception:
            run["underlying_candles"] = []
    return run


@router.get("/backtests/{run_id}/export")
def export_options_backtest_csv(run_id: str) -> Response:
    run = get_option_backtest_run_by_id(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Option backtest run {run_id} not found.")

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "trade_number",
            "trading_symbol",
            "instrument_key",
            "option_type",
            "strike_price",
            "expiry_date",
            "direction_signal",
            "signal_spot_price",
            "entry_time",
            "exit_time",
            "entry_premium",
            "exit_premium",
            "stop_premium",
            "target_premium",
            "lot_size",
            "lots",
            "quantity",
            "gross_pnl",
            "slippage_cost",
            "brokerage",
            "stt",
            "exchange_charges",
            "gst",
            "sebi_fees",
            "stamp_duty",
            "ipft",
            "total_costs",
            "net_pnl",
            "return_pct",
            "exit_reason",
            "holding_bars",
            "dte_at_entry",
            "dte_at_exit",
            "mfe_premium",
            "mae_premium",
            "greeks_source",
        ]
    )
    for t in run.get("trades") or []:
        writer.writerow(
            [
                t.get("trade_number"),
                t.get("trading_symbol"),
                t.get("instrument_key"),
                t.get("option_type"),
                t.get("strike_price"),
                t.get("expiry_date"),
                t.get("direction_signal"),
                t.get("signal_spot_price"),
                t.get("entry_time"),
                t.get("exit_time"),
                t.get("entry_premium"),
                t.get("exit_premium"),
                t.get("stop_premium"),
                t.get("target_premium"),
                t.get("lot_size"),
                t.get("lots"),
                t.get("quantity"),
                t.get("gross_pnl"),
                t.get("slippage_cost"),
                t.get("brokerage"),
                t.get("stt"),
                t.get("exchange_charges"),
                t.get("gst"),
                t.get("sebi_fees"),
                t.get("stamp_duty"),
                t.get("ipft"),
                t.get("total_costs"),
                t.get("net_pnl"),
                t.get("return_pct"),
                t.get("exit_reason"),
                t.get("holding_bars"),
                t.get("dte_at_entry"),
                t.get("dte_at_exit"),
                t.get("mfe_premium"),
                t.get("mae_premium"),
                t.get("greeks_source"),
            ]
        )

    csv_bytes = output.getvalue().encode("utf-8")
    return Response(
        content=csv_bytes,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="options_backtest_{run_id}.csv"'},
    )


@router.post("/backtests/compare")
def compare_options_strategies(payload: OptionCompareRequestIn) -> dict[str, Any]:
    if payload.configs:
        full_runs: list[dict[str, Any]] = []
        for cfg in payload.configs:
            r = run_options_backtest(cfg, persist=True)
            full_runs.append(r)
        return {
            "count": len(full_runs),
            "comparison": full_runs,
            "comparisons": full_runs,
        }

    runs: list[dict[str, Any]] = []
    base = payload.base_config or OptionBacktestConfigIn()

    if payload.compare_dimension == "strategy":
        strat_ids = payload.strategy_ids or [
            "strat_ema_trend_pullback",
            "strat_inverse_ema_pullback",
            "strat_india_orb_pdh_pdl",
        ]
        for sid in strat_ids:
            cfg = base.model_copy(update={"strategy_id": sid})
            r = run_options_backtest(cfg, persist=True)
            runs.append(
                {
                    "label": f"{r['strategy_name']} ({sid})",
                    "run_id": r["id"],
                    "strategy_id": sid,
                    "strike_selection": cfg.strike_selection,
                    "direction_mapping": cfg.direction_mapping,
                    "option_timeframe": cfg.option_timeframe,
                    "metrics": r["metrics"],
                }
            )
    elif payload.compare_dimension == "direction_mapping":
        for dm in ("both", "ce_only", "pe_only", "inverse"):
            cfg = base.model_copy(update={"direction_mapping": dm})
            r = run_options_backtest(cfg, persist=True)
            runs.append(
                {
                    "label": f"Direction: {dm.upper()}",
                    "run_id": r["id"],
                    "strategy_id": cfg.strategy_id,
                    "strike_selection": cfg.strike_selection,
                    "direction_mapping": dm,
                    "option_timeframe": cfg.option_timeframe,
                    "metrics": r["metrics"],
                }
            )
    else:  # strike_selection
        strikes = payload.strike_selections or ["ITM_1", "ATM", "OTM_1", "OTM_2"]
        for sm in strikes:
            cfg = base.model_copy(update={"strike_selection": sm})
            r = run_options_backtest(cfg, persist=True)
            runs.append(
                {
                    "label": f"Strike: {sm}",
                    "run_id": r["id"],
                    "strategy_id": cfg.strategy_id,
                    "strike_selection": sm,
                    "direction_mapping": cfg.direction_mapping,
                    "option_timeframe": cfg.option_timeframe,
                    "metrics": r["metrics"],
                }
            )

    return {
        "compare_dimension": payload.compare_dimension,
        "count": len(runs),
        "comparisons": runs,
    }
