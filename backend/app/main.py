from __future__ import annotations

import asyncio
import inspect
import json
import logging
import random
import secrets
import time
import weakref
from contextlib import asynccontextmanager
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from websockets.asyncio.client import connect as websocket_connect
from websockets.exceptions import ConnectionClosed, InvalidStatus
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError

from app.api.options import router as options_router
from app.api.swing import router as swing_router
from app.api.nse_swing import router as nse_swing_router
from app.market_features.api import router as market_features_router
from app.screening.api import router as screening_router
from app.research.api import router as research_router
from app.trading.api import router as trading_router
from app.platform.api_v1 import router as platform_v1_router
from app.pattern_event_intel.api import router as pattern_event_intel_router
from app.quant_research.api import router as quant_research_router
from app.research_factory.api import router as research_factory_router
from app.multibagger.api import router as multibagger_router
from app.strategy_evolution.api import router as strategy_evolution_router
# Note: Strategy Evolution background worker runs as an independent DB-fenced standalone process
# (`backend/scripts/run_evolution_worker.py --mode daemon`), NOT inside Uvicorn/FastAPI workers,
# so API restarts never kill the worker and multiple API workers never spawn duplicate schedulers.

from app import config
from app.providers.upstox import INTERVAL_TO_MINUTES, UpstoxClient, UpstoxProviderError
from app.providers.proto_decoder import decode_feed_response
from app.providers.rate_limiter import default_rate_limiter
from app.services.market_data import (
    get_historical_candles_coalesced,
    invalidate_candle_cache,
    shutdown_market_data,
)
from app.services.observability import metrics
from app.schemas.market import (
    BacktestConfig,
    BacktestMetrics,
    BacktestRunOut,
    BacktestRunRequest,
    BacktestSummaryOut,
    BatchBacktestRequest,
    DataCoverageOut,
    HealthOut,
    HistoryOut,
    InstrumentOut,
    Interval,
    LevelOut,
    LevelsOut,
    SensitivityCell,
    SensitivityRequest,
    SensitivityResult,
    StrategyCreate,
    StrategyOut,
    StrategyUpdate,
    StrategyVersionOut,
    WalkForwardRequest,
    WalkForwardResult,
)
from app.services.demo_data import (
    INSTRUMENTS,
    build_history,
    build_history_range,
    build_levels,
    get_instrument,
    get_session_previous_closes,
    list_instruments,
    validate_candles,
)
from app.services.market_session import (
    MARKET_CLOSE_TIME,
    MARKET_OPEN_TIME,
    ORB_END_TIME,
    get_previous_trading_day,
    get_previous_trading_week_days,
    get_trading_days,
    is_trading_day,
)
from app.services.strategies import (
    DEFAULT_CONFIRMATION_MAPPING,
    VALID_SETUP_TIMEFRAMES,
    get_strategy_engine,
)
from app.services.backtester import (
    build_mirror_backtest_run,
    compute_config_hash,
    resolve_paired_strategy_id,
    run_backtest_simulation,
)
from app.storage.database import (
    delete_strategy,
    dispose_database_engine,
    get_backtest_run,
    get_cached_candles,
    get_strategy,
    initialize_database,
    list_backtest_runs,
    list_strategies,
    ping_database,
    save_backtest_run,
    save_strategy,
    update_strategy,
    upsert_candles,
    verify_database_schema,
)

logging.basicConfig(level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO), format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("market_lab")
IST = ZoneInfo("Asia/Kolkata")

upstox_client = UpstoxClient(
    config.UPSTOX_ACCESS_TOKEN,
    api_base_url=config.UPSTOX_API_BASE_URL,
    instrument_master_url=config.UPSTOX_INSTRUMENT_MASTER_URL,
    timeout_seconds=config.UPSTOX_HTTP_TIMEOUT_SECONDS,
)

_backtest_worker_semaphores: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})
_DEV_ENVIRONMENTS = frozenset({"development", "dev", "local", "test"})


def _get_backtest_worker_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _backtest_worker_semaphores.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(max(1, config.BACKTEST_MAX_CONCURRENT_WORKERS))
        _backtest_worker_semaphores[loop] = sem
    return sem


async def _call_upstox(async_method: str, sync_method: str, *args: Any, **kwargs: Any) -> Any:
    """Invoke native async UpstoxClient coroutine when available; offload sync test doubles via to_thread."""
    async_fn = getattr(upstox_client, async_method, None)
    if inspect.iscoroutinefunction(async_fn):
        return await async_fn(*args, **kwargs)
    sync_fn = getattr(upstox_client, sync_method)
    return await asyncio.to_thread(sync_fn, *args, **kwargs)


def _extract_forwarded_hosts(request: Request) -> list[str]:
    hosts: list[str] = []
    xff = request.headers.get("X-Forwarded-For")
    if xff:
        hosts.extend(part.strip().lower() for part in xff.split(",") if part.strip())
    x_real_ip = request.headers.get("X-Real-IP")
    if x_real_ip and x_real_ip.strip():
        hosts.append(x_real_ip.strip().lower())
    forwarded = request.headers.get("Forwarded")
    if forwarded:
        for segment in forwarded.split(","):
            for pair in segment.split(";"):
                k, _, v = pair.strip().partition("=")
                if k.lower() == "for" and v:
                    cleaned = v.strip().strip('"').strip("[]").lower()
                    if ":" in cleaned and not cleaned.startswith("::"):
                        cleaned = cleaned.split(":", 1)[0]
                    if cleaned:
                        hosts.append(cleaned)
    return hosts


def _require_diagnostics_access(request: Request) -> None:
    """Restrict diagnostics routes to local-development loopback or authenticated admin token contexts."""
    if not config.DIAGNOSTICS_ENABLED:
        raise HTTPException(status_code=403, detail="Diagnostics endpoints are disabled in this environment.")

    expected_token = (config.DIAGNOSTICS_ADMIN_TOKEN or "").strip()
    if expected_token:
        provided_token = request.headers.get("X-Diagnostics-Token", "")
        if not provided_token or not secrets.compare_digest(provided_token, expected_token):
            raise HTTPException(
                status_code=401,
                detail="Valid X-Diagnostics-Token header is required for diagnostics access.",
            )
        return

    if config.APP_ENV.strip().lower() not in _DEV_ENVIRONMENTS:
        raise HTTPException(
            status_code=403,
            detail="Diagnostics endpoints require DIAGNOSTICS_ADMIN_TOKEN outside local development.",
        )

    client_host = (request.client.host if request.client else "").strip().lower()
    if client_host not in _LOOPBACK_HOSTS:
        raise HTTPException(
            status_code=403,
            detail="Unauthenticated diagnostics access is restricted to local loopback connections.",
        )

    forwarded_hosts = _extract_forwarded_hosts(request)
    if any(h not in _LOOPBACK_HOSTS for h in forwarded_hosts):
        raise HTTPException(
            status_code=403,
            detail="Proxied external requests to diagnostics require DIAGNOSTICS_ADMIN_TOKEN.",
        )


def _demo_date() -> date:
    try:
        return date.fromisoformat(config.DEMO_SESSION_DATE)
    except ValueError:
        logger.warning("Invalid DEMO_SESSION_DATE; using 2026-10-14 fixture date")
        return date(2026, 10, 14)


def _map_provider_error(exc: UpstoxProviderError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


async def _gather_cancelling_siblings(*coros):
    """Run coroutines concurrently and cancel unfinished sibling tasks immediately on failure."""
    tasks = [asyncio.create_task(c) for c in coros]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        pending = [t for t in tasks if not t.done()]
        for t in pending:
            t.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        raise


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await asyncio.to_thread(initialize_database)
        is_up = await asyncio.to_thread(ping_database)
        app.state.database_status = "connected" if is_up else "unavailable"
    except SQLAlchemyError as exc:
        app.state.database_status = "unavailable"
        logger.warning("PostgreSQL unavailable; continuing without persistence (%s)", type(exc).__name__)
    try:
        yield
    finally:
        await shutdown_market_data()
        aclose_fn = getattr(upstox_client, "aclose", None)
        if inspect.iscoroutinefunction(aclose_fn):
            await aclose_fn()
        close_fn = getattr(upstox_client, "close", None)
        if callable(close_fn):
            await asyncio.to_thread(close_fn)
        await asyncio.to_thread(dispose_database_engine)


app = FastAPI(
    title="Market Lab API",
    version="0.5.0",
    description="Track B: Live Indian Market Chart, Strategy Lab & Backtesting Workstation.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[config.FRONTEND_ORIGIN, "http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

_PUBLIC_HEALTH_PATHS = frozenset({"/health", "/api/health", "/api/v1/system/health", "/docs", "/openapi.json", "/redoc"})


@app.middleware("http")
async def api_access_guard_middleware(request: Request, call_next):
    """Protect /api/* endpoints via bearer token (if MARKETLAB_API_TOKEN configured) or strict loopback isolation."""
    if request.method == "OPTIONS" or request.url.path in _PUBLIC_HEALTH_PATHS or not request.url.path.startswith("/api/"):
        return await call_next(request)

    expected_token = (config.MARKETLAB_API_TOKEN or "").strip()
    if expected_token:
        auth_hdr = (request.headers.get("Authorization") or "").strip()
        bearer = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
        x_api_token = (request.headers.get("X-API-Token") or "").strip()
        provided = bearer or x_api_token
        if not provided or not secrets.compare_digest(provided, expected_token):
            return JSONResponse(status_code=401, content={"detail": "Valid bearer or X-API-Token required."})
        return await call_next(request)

    # Diagnostics routes enforce their own admin-token & loopback gate (`_require_diagnostics_access`).
    # When DIAGNOSTICS_ADMIN_TOKEN is configured, delegate `/api/diagnostics/*` auth to that dependency
    # so valid `X-Diagnostics-Token` requests succeed over reverse proxies while invalid/missing ones return 401.
    if request.url.path.startswith("/api/diagnostics/") and (config.DIAGNOSTICS_ADMIN_TOKEN or "").strip():
        return await call_next(request)

    client_host = (request.client.host if request.client else "").strip().lower()
    if client_host not in _LOOPBACK_HOSTS:
        return JSONResponse(
            status_code=403,
            content={"detail": "API access is restricted to local loopback connections unless MARKETLAB_API_TOKEN is configured."},
        )
    forwarded_hosts = _extract_forwarded_hosts(request)
    if any(h not in _LOOPBACK_HOSTS for h in forwarded_hosts):
        return JSONResponse(
            status_code=403,
            content={"detail": "Proxied external API requests require MARKETLAB_API_TOKEN."},
        )
    return await call_next(request)

app.include_router(swing_router, prefix="/api/swing", tags=["Swing Trading"])
app.include_router(options_router, prefix="/api/options", tags=["Options Lab"])
app.include_router(nse_swing_router, prefix="/api/nse-swing", tags=["NSE Swing Selection Engine"])
app.include_router(market_features_router, prefix="/api", tags=["Phase 2 Market & Stock Features"])
app.include_router(screening_router, prefix="/api/screening", tags=["Phase 3 Eligibility Screening & Ranking"])
app.include_router(research_router, prefix="/api/research", tags=["Phase 4 News, Catalysts, F&O & Complete Research"])
app.include_router(trading_router, prefix="/api/trading", tags=["Phase 5 Conditional Plans & Paper Trading (NO REAL ORDERS)"])
app.include_router(platform_v1_router, prefix="/api/v1", tags=["Phase 6 Unified Application API v1 (PAPER ONLY)"])
app.include_router(pattern_event_intel_router, prefix="/api/nse-swing/intel", tags=["Pattern & Event-Response Intelligence (72 Patterns / 412 Events)"])
app.include_router(quant_research_router, prefix="/api/nse-swing/quant-lab", tags=["Quantitative Research Lab & Forward Holdout"])
app.include_router(research_factory_router, prefix="/api/nse-swing/research-factory", tags=["Quant Research Factory (Append-Only Paper Sandbox)"])
app.include_router(multibagger_router, prefix="/api/multibagger", tags=["Multibagger Lab (NSE 5-Year Wealth Creation Research)"])
app.include_router(strategy_evolution_router, tags=["Strategy Evolution Lab (4-Domain Autonomous Research & Shadow Paper Only)"])


@app.exception_handler(UpstoxProviderError)
async def handle_upstox_provider_error(_request: Request, exc: UpstoxProviderError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


# ============================================================================
# Core Market & History Endpoints
# ============================================================================

@app.get("/api/health", response_model=HealthOut)
def health() -> HealthOut:
    try:
        db = "connected" if ping_database() else "unavailable"
    except SQLAlchemyError:
        db = "unavailable"

    if config.MARKET_DATA_MODE == "upstox":
        configured = upstox_client.configured
        note = (
            "Upstox historical & live feed mode configured."
            if configured else
            "Upstox mode selected but UPSTOX_ACCESS_TOKEN is missing from backend/.env."
        )
        return HealthOut(mode="upstox", database=db, provider_configured=configured, note=note)
    return HealthOut(mode="demo", database=db, provider_configured=False, note="Synthetic demo data only; no broker feed connected.")


@app.get("/api/instruments", response_model=list[InstrumentOut])
async def instruments() -> list[InstrumentOut]:
    if config.MARKET_DATA_MODE == "upstox":
        try:
            return await _call_upstox("alist_instruments", "list_instruments")
        except UpstoxProviderError as exc:
            raise _map_provider_error(exc) from exc
    return list_instruments()


def _sanitize_history_candles(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip extra keys (such as adjustment metadata) so CandleOut validation remains strict."""
    return [
        {
            "time": int(c["time"]),
            "open": float(c["open"]),
            "high": float(c["high"]),
            "low": float(c["low"]),
            "close": float(c["close"]),
            "volume": c.get("volume"),
        }
        for c in candles
    ]


@app.get("/api/chart/history", response_model=HistoryOut)
async def chart_history(
    instrument_key: str | None = Query(default=None, min_length=1, max_length=120),
    interval: Interval = "1m",
    session_date: date | None = None,
    range_days: int | None = Query(default=None, ge=1, le=2000),
    start_date: date | None = None,
    end_date: date | None = None,
    adjust_corporate_actions: bool = False,
    ca_as_of_date: date | None = None,
) -> HistoryOut:
    if config.MARKET_DATA_MODE == "upstox" and not (instrument_key and instrument_key.startswith("DEMO:")):
        try:
            if instrument_key:
                key = instrument_key
            else:
                available = await _call_upstox("alist_instruments", "list_instruments")
                key = available[0].instrument_key if available else ""
            instrument = await _call_upstox("aresolve_instrument", "resolve_instrument", key)

            first_prev_close: float | None = None
            prev_close: float | None = None
            fetch_interval: Interval = "1d" if interval == "1w" else interval
            has_explicit_window = start_date is not None or end_date is not None

            if has_explicit_window or (range_days and range_days > 1) or interval == "1w":
                if has_explicit_window:
                    eff_end = end_date or session_date or datetime.now(IST).date()
                    while not is_trading_day(eff_end):
                        eff_end -= timedelta(days=1)
                    if start_date is not None:
                        start_d = min(start_date, eff_end)
                    else:
                        lookback = range_days or (730 if interval == "1w" else 180)
                        start_d = eff_end - timedelta(days=lookback)
                    end_d = eff_end
                else:
                    span_days = range_days or (730 if interval == "1w" else 180)
                    if session_date:
                        end_d = session_date
                        while not is_trading_day(end_d):
                            end_d -= timedelta(days=1)
                    else:
                        now_ist = datetime.now(IST)
                        if not is_trading_day(now_ist.date()) or now_ist.time() < MARKET_OPEN_TIME:
                            end_d = get_previous_trading_day(now_ist.date())
                        else:
                            end_d = now_ist.date()

                    if fetch_interval == "1d" and span_days > 30:
                        start_d = end_d - timedelta(days=int(span_days * 1.45))
                    else:
                        current_d = end_d
                        days_found = [current_d]
                        while len(days_found) < span_days:
                            current_d = get_previous_trading_day(current_d)
                            days_found.insert(0, current_d)
                        start_d = days_found[0]

                d0 = get_previous_trading_day(start_d)

                candles, source = await get_historical_candles_coalesced(
                    instrument.instrument_key, fetch_interval, start_d, end_d, upstox_client=upstox_client,
                )
                candles = [c.model_dump() if hasattr(c, "model_dump") else dict(c) for c in candles]

                # Fallback: if resolving the latest window returned 0 candles, fall back to recent cached session
                if not candles and not has_explicit_window and session_date is None:
                    cached_recent = get_cached_candles(instrument.instrument_key, fetch_interval, end_d - timedelta(days=30), end_d)
                    if cached_recent:
                        from app.services.market_session import to_ist_datetime
                        latest_epoch = cached_recent[-1]["time"]
                        latest_cached_date = to_ist_datetime(latest_epoch).date()
                        end_d = latest_cached_date
                        current_d = end_d
                        days_found = [current_d]
                        while len(days_found) < span_days:
                            current_d = get_previous_trading_day(current_d)
                            days_found.insert(0, current_d)
                        start_d = days_found[0]
                        candles, source = await get_historical_candles_coalesced(
                            instrument.instrument_key, fetch_interval, start_d, end_d, upstox_client=upstox_client,
                        )
                        candles = [c.model_dump() if hasattr(c, "model_dump") else dict(c) for c in candles]

                if interval == "1w" and candles:
                    from app.services.swing.data_service import aggregate_weekly_candles

                    candles = _sanitize_history_candles(aggregate_weekly_candles(candles))
                    source = "cache_aggregated"
                actual_date = end_d
                message = f"Loaded {len(candles)} {interval} candles across {start_d.isoformat()} → {end_d.isoformat()}."

                # Prior session close (Day 0 close for Day 1)
                try:
                    d0_candles, _ = await _call_upstox("_afetch_date", "_fetch_date", instrument, "1d", d0)
                    if d0_candles:
                        first_prev_close = float(d0_candles[-1]["close"])
                except Exception:
                    pass
                # Day 1 close (previous close for Day 2)
                try:
                    d1_candles, _ = await _call_upstox("_afetch_date", "_fetch_date", instrument, "1d", start_d)
                    if d1_candles:
                        prev_close = float(d1_candles[-1]["close"])
                except Exception:
                    pass
            else:
                target_date = session_date
                if not target_date:
                    now_ist = datetime.now(IST)
                    if not is_trading_day(now_ist.date()) or now_ist.time() < MARKET_OPEN_TIME:
                        target_date = get_previous_trading_day(now_ist.date())
                    else:
                        target_date = now_ist.date()

                actual_date, source, candles, message = await _call_upstox(
                    "afetch_history", "fetch_history", instrument, interval, target_date,
                )
                candles = [c.model_dump() if hasattr(c, "model_dump") else dict(c) for c in candles]
                if not candles and session_date is None:
                    cached_recent = get_cached_candles(instrument.instrument_key, interval, target_date - timedelta(days=15), target_date)
                    if cached_recent:
                        from app.services.market_session import to_ist_datetime
                        latest_epoch = cached_recent[-1]["time"]
                        latest_cached_date = to_ist_datetime(latest_epoch).date()
                        actual_date, source, candles, message = await _call_upstox(
                            "afetch_history", "fetch_history", instrument, interval, latest_cached_date,
                        )
                        candles = [c.model_dump() if hasattr(c, "model_dump") else dict(c) for c in candles]
                d0 = get_previous_trading_day(actual_date)
                try:
                    d0_candles, _ = await _call_upstox("_afetch_date", "_fetch_date", instrument, "1d", d0)
                    if d0_candles:
                        prev_close = float(d0_candles[-1]["close"])
                        first_prev_close = prev_close
                except Exception:
                    pass
        except UpstoxProviderError as exc:
            raise _map_provider_error(exc) from exc

        was_ca_adjusted = False
        if adjust_corporate_actions and candles:
            from app.services.swing.corporate_actions import get_corporate_action_manager

            candles = [c.model_dump() if hasattr(c, "model_dump") else dict(c) for c in candles]
            candles, was_ca_adjusted = get_corporate_action_manager().adjust_candle_series(
                instrument.symbol,
                candles,
                as_of_date=ca_as_of_date,
            )
            candles = _sanitize_history_candles(candles)

        try:
            validate_candles(candles)
        except ValueError as exc:
            logger.warning("Rejected invalid Upstox candles (%s)", type(exc).__name__)
            raise HTTPException(status_code=502, detail="Upstox candle data failed OHLC/timestamp validation; display blocked.") from exc
        if source == "demo":
            source = "synthetic_fixture"
        elif source not in (
            "synthetic_fixture",
            "upstox_intraday",
            "upstox_historical",
            "cache_aggregated",
            "database_cache",
            "memory_cache",
        ):
            source = "upstox_historical"
        if candles and not was_ca_adjusted and interval != "1w" and source not in ("database_cache", "memory_cache"):
            try:
                await asyncio.to_thread(upsert_candles, instrument.instrument_key, interval, candles)
            except SQLAlchemyError as exc:
                logger.info("Historical candle persistence unavailable (%s); serving provider response", type(exc).__name__)
        volume_semantics = instrument.volume_label or "Index traded volume is not semantically valid and is intentionally omitted."
        return HistoryOut(
            instrument=instrument,
            interval=interval,
            session_date=actual_date,
            source=source,
            demo_only=False,
            volume_semantics=volume_semantics,
            candle_count=len(candles),
            candles=candles,
            message=message,
            previous_close=prev_close,
            first_session_previous_close=first_prev_close,
        )

    instrument_key = instrument_key or "DEMO:NIFTY50"
    try:
        instrument = get_instrument(instrument_key)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Unknown demo instrument key. Choose from /api/instruments.") from exc
    has_demo_window = start_date is not None or end_date is not None or (range_days and range_days > 1) or interval == "1w"
    if not has_demo_window and session_date is not None and session_date.weekday() >= 5:
        raise HTTPException(status_code=422, detail="Weekend session_date has no trading session.")

    fixture_date = end_date or session_date or _demo_date()
    while fixture_date.weekday() >= 5:
        fixture_date -= timedelta(days=1)

    first_prev_close, prev_close = get_session_previous_closes(instrument_key, fixture_date)
    demo_fetch_interval: Interval = "1d" if interval == "1w" else interval

    if has_demo_window:
        if start_date is not None:
            start_d = min(start_date, fixture_date)
        elif demo_fetch_interval == "1d" and (range_days or 0) > 30:
            start_d = fixture_date - timedelta(days=int((range_days or 180) * 1.45))
        else:
            span = range_days or (730 if interval == "1w" else 180)
            current_d = fixture_date
            days_found = [current_d]
            while len(days_found) < span:
                current_d -= timedelta(days=1)
                if current_d.weekday() < 5:
                    days_found.insert(0, current_d)
            start_d = days_found[0]
        candles, _ = await get_historical_candles_coalesced(
            instrument_key,
            demo_fetch_interval,
            start_d,
            fixture_date,
        )
        if interval == "1w" and candles:
            from app.services.swing.data_service import aggregate_weekly_candles

            candles = _sanitize_history_candles(aggregate_weekly_candles(candles))
    else:
        candles = await asyncio.to_thread(build_history, instrument_key, interval, fixture_date)
        first_prev_close = prev_close

    was_ca_adjusted = False
    if adjust_corporate_actions and candles:
        from app.services.swing.corporate_actions import get_corporate_action_manager

        candles, was_ca_adjusted = get_corporate_action_manager().adjust_candle_series(
            instrument["symbol"],
            candles,
            as_of_date=ca_as_of_date,
        )
        candles = _sanitize_history_candles(candles)

    try:
        validate_candles(candles)
    except ValueError as exc:
        logger.error("Generated invalid fixtures (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Generated fixture validation failed") from exc
    if not has_demo_window and not was_ca_adjusted and interval != "1w":
        try:
            await asyncio.to_thread(upsert_candles, instrument_key, interval, candles)
        except SQLAlchemyError as exc:
            logger.info("Demo candle persistence unavailable (%s); serving fixture response", type(exc).__name__)
    return HistoryOut(
        instrument=InstrumentOut(**{key: value for key, value in instrument.items() if key not in ("base", "decimals")}),
        interval=interval,
        session_date=fixture_date,
        source="synthetic_fixture",
        demo_only=True,
        volume_semantics=instrument["volume_label"] or "No traded volume for an index fixture; volume is intentionally omitted.",
        candle_count=len(candles),
        candles=candles,
        previous_close=prev_close,
        first_session_previous_close=first_prev_close,
    )


@app.get("/api/chart/levels", response_model=LevelsOut)
def chart_levels(
    instrument_key: str | None = Query(default=None, min_length=1, max_length=120),
    session_date: date | None = None,
) -> LevelsOut:
    if config.MARKET_DATA_MODE == "upstox" and not (instrument_key and instrument_key.startswith("DEMO:")):
        return LevelsOut(
            instrument_key=instrument_key or "",
            session_date=session_date or _demo_date(),
            source="not_available",
            demo_only=False,
            opening_range_state="not_ready",
            levels=[],
            message="Level overlays are not supplied by the Upstox market-data feed; calculate client-side or from historical candle bars.",
        )

    instrument_key = instrument_key or "DEMO:NIFTY50"
    try:
        get_instrument(instrument_key)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Unknown demo instrument key. Choose from /api/instruments.") from exc
    fixture_date = session_date or _demo_date()
    if fixture_date.weekday() >= 5:
        raise HTTPException(status_code=422, detail="Demo fixture date must be a weekday; this demo does not model exchange holidays.")
    levels, opening_range_state = build_levels(instrument_key, fixture_date)
    return LevelsOut(
        instrument_key=instrument_key,
        session_date=fixture_date,
        source="synthetic_fixture",
        demo_only=True,
        opening_range_state=opening_range_state,
        levels=levels,
    )


# ============================================================================
# Strategy Lab Endpoints
# ============================================================================

@app.get("/api/strategies", response_model=list[StrategyOut])
def get_strategies() -> list[StrategyOut]:
    return [StrategyOut(**s) for s in list_strategies()]


@app.post("/api/strategies", response_model=StrategyOut)
def create_strategy_endpoint(data: StrategyCreate) -> StrategyOut:
    created = save_strategy(data.model_dump())
    return StrategyOut(**created)


@app.get("/api/strategies/{strategy_id}", response_model=StrategyOut)
def get_strategy_by_id(strategy_id: str) -> StrategyOut:
    strat = get_strategy(strategy_id)
    if strat is None:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return StrategyOut(**strat)


@app.put("/api/strategies/{strategy_id}", response_model=StrategyOut)
def update_strategy_by_id(strategy_id: str, data: StrategyUpdate) -> StrategyOut:
    try:
        updated = update_strategy(strategy_id, data.model_dump(exclude_unset=True))
        return StrategyOut(**updated)
    except KeyError:
        raise HTTPException(status_code=404, detail="Strategy not found")


@app.delete("/api/strategies/{strategy_id}")
def delete_strategy_by_id(strategy_id: str):
    success = delete_strategy(strategy_id)
    return {"status": "ok", "deleted": success}


# ============================================================================
# Backtesting Engine Endpoints
# ============================================================================

_BASE_MTF_ORB_TYPES = frozenset({
    "orb_version2",
    "orb-version2",
    "orb_v2",
    "orb_version2_2",
    "orb_version2.2",
    "orb-version2.2",
    "orb-version2_2",
    "orb_v2_2",
    "orb_v2.2",
    "orbversion2.2",
    "orbversion2_2",
    "orb_version2_failed_breakouts",
    "orb-version2-failed-breakouts",
    "orb_v2_failed_breakouts",
    "orbversion2strategy_failedbreakouts",
    "orb_version2_chart_reveals",
    "orb-version2-chart-reveals",
    "orb_v2_chart_reveals",
    "orbversion2strategy_chartreveals",
    "orb_version2_individual_charts",
    "orbversion2strategy_individualcharts",
    "orb_version2_directional_timing",
    "orb-version2-directional-timing",
    "orb_v2_directional_timing",
    "orbversion2strategy_directionaltiming",
    "orb_version2_code_fixes",
    "orb-version2-code-fixes",
    "orb_v2_code_fixes",
    "orbversion2strategy_codefixes",
    "orb_version2_3",
    "orb_version2.3",
    "orb-version2.3",
    "orb-version2_3",
    "orb_v2_3",
    "orb_v2.3",
    "orbversion2.3",
    "orbversion2_3",
    "orbversion2strategy_v2_3",
    "orb_v2_failed_wf1",
    "orb-v2-failed-wf1",
    "orb_version2_failed_wf1",
    "orbversion2strategy_failedbreakouts_wf1",
    "orb_v2_timing_wf1",
    "orb-v2-timing-wf1",
    "orb_version2_timing_wf1",
    "orbversion2strategy_directionaltiming_wf1",
    "orb_v2_3_pruned_wf1",
    "orb-v2-3-pruned-wf1",
    "orb_version2_3_pruned_wf1",
    "orbversion2strategy_v2_3_pruned_wf1",
})
_INVERSE_MTF_ORB_TYPES = (
    frozenset(f"inverse_{t}" for t in _BASE_MTF_ORB_TYPES)
    | frozenset(f"inverse-{t}" for t in _BASE_MTF_ORB_TYPES)
    | frozenset(f"strat_inverse_{t}" for t in _BASE_MTF_ORB_TYPES)
)
_MTF_ORB_TYPES = _BASE_MTF_ORB_TYPES | _INVERSE_MTF_ORB_TYPES

_ALL_ORB_TYPES = frozenset({
    "orb_version1",
    "orb-version1",
    "orb_v1",
    "orb",
    "orb_baseline",
    "strat_orb_baseline",
    "india_orb_pdh_pdl",
    "orb_pdh_pdl",
    "strat_india_orb_pdh_pdl",
    "inverse_orb_version1",
    "inverse-orb-version1",
    "inverse_orb_v1",
    "strat_inverse_orb_version1",
    "inverse_india_orb_pdh_pdl",
    "inverse_orb_pdh_pdl",
    "strat_inverse_india_orb_pdh_pdl",
    "inverse_orb_baseline",
    "strat_inverse_orb_baseline",
    *_MTF_ORB_TYPES,
})


def _resolve_mtf_entry_timeframe(
    setup_tf: Interval,
    params: dict[str, Any],
    override: dict[str, Any] | None,
) -> Interval:
    """Resolve valid LTF confirmation timeframe strictly lower than setup_tf."""
    if override and override.get("entry_timeframe"):
        return override["entry_timeframe"]
    cand = params.get("entry_timeframe")
    setup_min = INTERVAL_TO_MINUTES.get(setup_tf, 15)
    if (
        cand
        and cand in INTERVAL_TO_MINUTES
        and INTERVAL_TO_MINUTES[cand] < setup_min
        and params.get("setup_timeframe") == setup_tf
    ):
        return cand
    return DEFAULT_CONFIRMATION_MAPPING.get(setup_tf, "5m")


def _merge_strategy_params(
    strat_type: str,
    base_params: dict[str, Any],
    override: dict[str, Any] | None,
) -> dict[str, Any]:
    """Merge overrides while preventing MTF-only timeframe keys from polluting single-TF strategies."""
    params = dict(base_params)
    if override:
        st = (strat_type or "").lower()
        for k, v in override.items():
            if st not in _MTF_ORB_TYPES and k in ("setup_timeframe", "entry_timeframe"):
                continue
            params[k] = v
    return params


def _get_orb_range_timeframe(
    strat_type: str,
    params: dict[str, Any],
    exec_tf: Interval,
) -> Interval | None:
    """Return sub-timeframe needed to build [09:15, range_freeze) without look-ahead when exec_tf > orb_window."""
    st = (strat_type or "").lower()
    if st not in _ALL_ORB_TYPES or exec_tf == "1d":
        return None
    orb_win = max(1, int(params.get("orb_window_minutes", 15)))
    exec_min = INTERVAL_TO_MINUTES.get(exec_tf, 15)
    if exec_min <= orb_win:
        return None
    if orb_win % 15 == 0:
        return "15m"
    if orb_win % 5 == 0:
        return "5m"
    if orb_win % 3 == 0:
        return "3m"
    return "1m"


@app.post("/api/backtest/run", response_model=BacktestRunOut)
async def run_backtest_endpoint(req: BacktestRunRequest) -> BacktestRunOut:
    strat = await asyncio.to_thread(get_strategy, req.strategy_id)
    if strat is None:
        raise HTTPException(status_code=404, detail="Strategy not found")

    base_params = dict(strat["parameters"])
    version_num = req.strategy_version or strat["version"]
    if req.strategy_version and strat.get("versions"):
        for v in strat["versions"]:
            if v["version_number"] == req.strategy_version:
                base_params = dict(v["parameters"])
                break
    params = _merge_strategy_params(strat["strategy_type"], base_params, req.parameters_override)

    sim_timeframe = req.timeframe
    setup_candles = None
    range_candles = None
    st_lower = (strat["strategy_type"] or "").lower()
    if st_lower in _MTF_ORB_TYPES:
        setup_tf = req.timeframe
        if setup_tf in ("1m", "1d") or setup_tf not in VALID_SETUP_TIMEFRAMES:
            raise HTTPException(
                status_code=422,
                detail=f"Timeframe '{setup_tf}' is not supported as an ORB-version2 setup timeframe. Valid options: {VALID_SETUP_TIMEFRAMES}",
            )
        entry_tf = _resolve_mtf_entry_timeframe(setup_tf, base_params, req.parameters_override)
        params["setup_timeframe"] = setup_tf
        params["entry_timeframe"] = entry_tf
        sim_timeframe = entry_tf

    range_tf = _get_orb_range_timeframe(strat["strategy_type"], params, sim_timeframe)
    engine_inst = get_strategy_engine(strat["strategy_type"], params)

    if config.MARKET_DATA_MODE == "upstox" and not req.instrument_key.startswith("DEMO:"):
        try:
            instrument = await _call_upstox("aresolve_instrument", "resolve_instrument", req.instrument_key)
            symbol = instrument.symbol
        except UpstoxProviderError as exc:
            raise _map_provider_error(exc) from exc
    else:
        inst_dict = get_instrument(req.instrument_key if req.instrument_key in INSTRUMENTS else "DEMO:NIFTY50")
        symbol = inst_dict["symbol"]

    required_tfs: list[Interval] = list(
        dict.fromkeys(
            tf
            for tf in (
                sim_timeframe,
                req.timeframe if (st_lower in _MTF_ORB_TYPES and req.timeframe != sim_timeframe) else None,
                range_tf,
            )
            if tf is not None
        )
    )
    tf_results = await _gather_cancelling_siblings(
        *[
            get_historical_candles_coalesced(
                req.instrument_key, tf, req.start_date, req.end_date, upstox_client=upstox_client,
            )
            for tf in required_tfs
        ]
    )
    candles_by_tf = {tf: c_data for tf, (c_data, _) in zip(required_tfs, tf_results) if c_data}

    candles = candles_by_tf.get(sim_timeframe) or []
    if not candles:
        raise HTTPException(status_code=422, detail="No candles returned for the requested instrument and date range.")

    if st_lower in _MTF_ORB_TYPES and req.timeframe != sim_timeframe:
        setup_candles = candles_by_tf.get(req.timeframe)
    if range_tf is not None:
        range_candles = candles_by_tf.get(range_tf)

    def _simulate_and_persist() -> BacktestRunOut:
        t_start = time.perf_counter()
        result = run_backtest_simulation(
            strategy=engine_inst,
            strategy_id=strat["id"],
            strategy_name=strat["name"],
            strategy_version=version_num,
            instrument_key=req.instrument_key,
            symbol=symbol,
            timeframe=sim_timeframe,
            start_date=req.start_date,
            end_date=req.end_date,
            candles=candles,
            setup_candles=setup_candles,
            range_candles=range_candles,
            config=req.config,
        )
        metrics.record_backtest_run((time.perf_counter() - t_start) * 1000)
        try:
            save_backtest_run(result.model_dump(), [t.model_dump() for t in result.trades])
        except Exception as exc:
            logger.warning("Could not persist backtest run (%s)", type(exc).__name__)
        return result

    async with _get_backtest_worker_semaphore():
        return await asyncio.to_thread(_simulate_and_persist)


@app.post("/api/backtest/parallel", response_model=list[BacktestRunOut])
async def run_parallel_backtest_endpoint(req: BatchBacktestRequest) -> list[BacktestRunOut]:
    if not req.strategy_ids:
        raise HTTPException(status_code=422, detail="No strategy IDs provided.")

    if config.MARKET_DATA_MODE == "upstox" and not req.instrument_key.startswith("DEMO:"):
        try:
            instrument = await _call_upstox("aresolve_instrument", "resolve_instrument", req.instrument_key)
            symbol = instrument.symbol
        except UpstoxProviderError as exc:
            raise _map_provider_error(exc) from exc
    else:
        inst_dict = get_instrument(req.instrument_key if req.instrument_key in INSTRUMENTS else "DEMO:NIFTY50")
        symbol = inst_dict["symbol"]

    strats_by_id = await asyncio.to_thread(
        lambda: {sid: get_strategy(sid) for sid in dict.fromkeys(req.strategy_ids)}
    )

    # Determine all required timeframes across strategies (including sub-15m/15m ORB range source on 30m/1h)
    required_tfs: set[Interval] = {req.timeframe}
    for sid in req.strategy_ids:
        s = strats_by_id.get(sid)
        if not s:
            continue
        st = (s["strategy_type"] or "").lower()
        merged = _merge_strategy_params(st, s["parameters"], req.parameters_override)
        exec_tf: Interval = req.timeframe
        if st in _MTF_ORB_TYPES:
            setup_tf = req.timeframe
            if setup_tf not in ("1m", "1d") and setup_tf in VALID_SETUP_TIMEFRAMES:
                required_tfs.add(setup_tf)
                entry_tf = _resolve_mtf_entry_timeframe(setup_tf, s["parameters"], req.parameters_override)
                required_tfs.add(entry_tf)
                exec_tf = entry_tf
        range_tf = _get_orb_range_timeframe(st, merged, exec_tf)
        if range_tf is not None:
            required_tfs.add(range_tf)

    # 1. Fetch all required timeframes concurrently with Database-First caching & request coalescing
    candles_by_tf: dict[str, list[dict[str, Any]]] = {}
    tf_list = list(required_tfs)
    tf_coros = [
        get_historical_candles_coalesced(
            req.instrument_key, tf, req.start_date, req.end_date, upstox_client=upstox_client,
        )
        for tf in tf_list
    ]
    tf_results = await _gather_cancelling_siblings(*tf_coros)
    for tf, (c_data, source) in zip(tf_list, tf_results):
        if c_data:
            candles_by_tf[tf] = c_data

    if not candles_by_tf.get(req.timeframe) and not candles_by_tf:
        raise HTTPException(status_code=422, detail="No candles returned for the requested instrument and date range.")

    def _execute_strat(strat_id: str) -> BacktestRunOut:
        strat = strats_by_id.get(strat_id)
        if strat is None:
            strat = get_strategy(strat_id)
        if strat is None:
            raise HTTPException(status_code=404, detail=f"Strategy {strat_id} not found")

        st = (strat["strategy_type"] or "").lower()
        params = _merge_strategy_params(st, strat["parameters"], req.parameters_override)

        setup_candles = None
        range_candles = None
        strat_tf = req.timeframe
        if st in _MTF_ORB_TYPES:
            setup_tf = req.timeframe
            if setup_tf in ("1m", "1d") or setup_tf not in VALID_SETUP_TIMEFRAMES:
                raise HTTPException(
                    status_code=422,
                    detail=f"Timeframe '{setup_tf}' is not supported as an ORB-version2 setup timeframe. Valid options: {VALID_SETUP_TIMEFRAMES}",
                )
            entry_tf = _resolve_mtf_entry_timeframe(setup_tf, strat["parameters"], req.parameters_override)
            params["setup_timeframe"] = setup_tf
            params["entry_timeframe"] = entry_tf
            strat_tf = entry_tf
            if setup_tf in candles_by_tf and setup_tf != entry_tf:
                setup_candles = [dict(c) for c in candles_by_tf[setup_tf]]

        range_tf = _get_orb_range_timeframe(st, params, strat_tf)
        if range_tf is not None and range_tf in candles_by_tf:
            range_candles = [dict(c) for c in candles_by_tf[range_tf]]

        eng = get_strategy_engine(strat["strategy_type"], params)

        raw_target_candles = candles_by_tf.get(strat_tf) or candles_by_tf.get(req.timeframe) or []
        if not raw_target_candles:
            raise HTTPException(status_code=422, detail=f"No candles for timeframe {strat_tf}")
        target_candles = [dict(c) for c in raw_target_candles]

        run_result = run_backtest_simulation(
            strategy=eng,
            strategy_id=strat["id"],
            strategy_name=strat["name"],
            strategy_version=strat["version"],
            instrument_key=req.instrument_key,
            symbol=symbol,
            timeframe=strat_tf,
            start_date=req.start_date,
            end_date=req.end_date,
            candles=target_candles,
            setup_candles=setup_candles,
            range_candles=range_candles,
            config=req.config,
        )

        try:
            save_backtest_run(run_result.model_dump(), [t.model_dump() for t in run_result.trades])
        except Exception as exc:
            logger.warning("Could not persist parallel backtest run %s (%s)", strat_id, type(exc).__name__)

        return run_result

    # 2. Run concurrently across bounded worker threads to prevent DB pool exhaustion
    worker_sem = _get_backtest_worker_semaphore()

    async def _run_bounded(sid: str) -> BacktestRunOut:
        async with worker_sem:
            return await asyncio.to_thread(_execute_strat, sid)

    t_start = time.perf_counter()
    results = await asyncio.gather(*(_run_bounded(sid) for sid in req.strategy_ids))
    metrics.record_backtest_run((time.perf_counter() - t_start) * 1000)
    return list(results)


@app.get("/api/backtest/runs", response_model=list[BacktestSummaryOut])
def list_backtest_runs_endpoint(strategy_id: str | None = None, limit: int = 500) -> list[BacktestSummaryOut]:
    runs = list_backtest_runs(strategy_id, limit=limit)
    return [BacktestSummaryOut(**r) for r in runs]


@app.get("/api/backtest/runs/{run_id}", response_model=BacktestRunOut)
def get_backtest_run_details(run_id: str) -> BacktestRunOut:
    run = get_backtest_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Backtest run not found")
    return BacktestRunOut(**run)


@app.get("/api/backtest/runs/{run_id}/mirror", response_model=BacktestRunOut)
def get_mirror_backtest_run_details(run_id: str, include_costs: bool = False) -> BacktestRunOut:
    """Return a Diagnostic Mirror-Backtest (Test B — Opposite-performance benchmark) for any saved run."""
    run = get_backtest_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Backtest run not found")
    return build_mirror_backtest_run(run, include_costs=include_costs)


@app.get("/api/backtest/runs/{run_id}/export")
def export_backtest_csv(run_id: str, mode: str = "standard", include_costs: bool = False):
    import csv as _csv
    import io as _io

    raw_run = get_backtest_run(run_id)
    if raw_run is None:
        raise HTTPException(status_code=404, detail="Backtest run not found")

    if mode.strip().lower() == "mirror":
        run = build_mirror_backtest_run(raw_run, include_costs=include_costs).model_dump()
    else:
        run = raw_run

    snap = dict(run.get("config_snapshot") or {})
    strat_id = str(run.get("strategy_id") or snap.get("strategy_id") or "")
    paired_inv_id = snap.get("paired_inverse_strategy_id") or resolve_paired_strategy_id(strat_id.removesuffix("_mirror")) or ""
    strat_ver = int(run.get("strategy_version") or snap.get("strategy_version") or 1)
    exec_model = str(snap.get("execution_model") or (run.get("config") or {}).get("execution_model") or "synthetic_index")
    cfg_hash = snap.get("config_hash") or compute_config_hash(
        snap,
        strategy_id=strat_id,
        strategy_version=strat_ver,
        include_strategy_identity=True,
    )
    shared_exec_hash = snap.get("shared_execution_hash") or compute_config_hash(
        snap,
        strategy_id=strat_id,
        strategy_version=strat_ver,
        include_strategy_identity=False,
    )
    data_hash = str(snap.get("data_hash") or "")
    eff_params_json = json.dumps(snap.get("strategy_parameters") or {}, sort_keys=True, separators=(",", ":"))

    buf = _io.StringIO()
    writer = _csv.writer(buf, lineterminator="\n")
    writer.writerow([
        "Trade #",
        "Symbol",
        "Direction",
        "Entry Time (IST)",
        "Exit Time (IST)",
        "Signal Price",
        "Entry Price",
        "Exit Price",
        "Quantity",
        "Stop Loss",
        "Target",
        "Gross PnL (INR)",
        "Slippage Impact (INR)",
        "Brokerage (INR)",
        "Other Statutory Charges (INR)",
        "Costs (INR)",
        "Net PnL (INR)",
        "Return %",
        "Realized R",
        "Exit Reason",
        "Holding Bars",
        "MFE (pts)",
        "MFE (R)",
        "MAE (pts)",
        "MAE (R)",
        "Setup TF",
        "Entry TF",
        "ORH",
        "ORL",
        "OR Width",
        "Breakout Buffer",
        "LTF ATR",
        "Body/Range Ratio",
        "Close Position",
        "EMA Trend Context",
        "Signal-to-Open Gap",
        "Fill-to-OR Extension",
        "Failure Classification",
        "Continuation Mode",
        "MFE Bar1 (R)",
        "MFE Bar2 (R)",
        "MFE Bar3 (R)",
        "Bars Outside OR",
        "OR Acceptance Held",
        "Continuation Exit",
        "Target Sacrificed",
        "Run ID",
        "Strategy ID",
        "Paired Inverse Strategy ID",
        "Strategy Version",
        "Execution Model",
        "Config Hash",
        "Shared Execution Hash",
        "Data Hash",
        "Effective Parameters",
    ])
    for t in run["trades"]:
        entry_ist = datetime.fromtimestamp(t["entry_time"], tz=timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")
        exit_ist = datetime.fromtimestamp(t["exit_time"], tz=timezone.utc).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")
        diag = t.get("diagnostics") or {}
        writer.writerow([
            t["trade_number"],
            t["symbol"],
            t["direction"],
            entry_ist,
            exit_ist,
            t.get("signal_price", ""),
            t["entry_price"],
            t["exit_price"],
            t["quantity"],
            t["stop_loss"],
            t["target"],
            t["gross_pnl"],
            t.get("slippage_impact", 0.0),
            t.get("brokerage", 0.0),
            t.get("other_charges", 0.0),
            t["brokerage_and_costs"],
            t["net_pnl"],
            f"{t['return_pct']}%",
            t.get("realized_r", 0.0),
            t["exit_reason"],
            t["holding_duration_bars"],
            t.get("mfe_points", 0.0),
            t.get("mfe_r", 0.0),
            t.get("mae_points", 0.0),
            t.get("mae_r", 0.0),
            diag.get("setup_timeframe", run.get("setup_timeframe") or ""),
            diag.get("entry_timeframe", run.get("confirmation_timeframe") or run.get("timeframe") or ""),
            diag.get("orb_high", ""),
            diag.get("orb_low", ""),
            diag.get("orb_width", ""),
            diag.get("breakout_buffer_points", ""),
            diag.get("atr_at_confirmation", ""),
            diag.get("candle_body_to_range_ratio", ""),
            diag.get("candle_close_position", ""),
            diag.get("ema_trend_context", ""),
            diag.get("signal_close_to_next_open_gap", ""),
            diag.get("actual_fill_to_or_boundary", ""),
            diag.get("trade_failure_classification", ""),
            diag.get("continuation_mode_applied", ""),
            diag.get("mfe_r_bar1", ""),
            diag.get("mfe_r_bar2", ""),
            diag.get("mfe_r_bar3", ""),
            diag.get("bars_held_outside_or", ""),
            diag.get("all_closes_outside_or", ""),
            diag.get("continuation_exit_triggered", ""),
            diag.get("eventual_target_sacrificed", ""),
            run.get("id", run_id),
            strat_id,
            paired_inv_id,
            strat_ver,
            exec_model,
            cfg_hash,
            shared_exec_hash,
            data_hash,
            eff_params_json,
        ])
    csv_content = buf.getvalue()
    filename_suffix = "_mirror" if mode.strip().lower() == "mirror" else ""
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=backtest_{run_id}{filename_suffix}.csv"},
    )


@app.get("/api/diagnostics/metrics", dependencies=[Depends(_require_diagnostics_access)])
async def get_metrics_endpoint():
    """Return real-time operational and caching performance metrics (local dev or admin token only)."""
    return metrics.get_summary()


@app.get("/api/diagnostics/schema", dependencies=[Depends(_require_diagnostics_access)])
async def get_schema_diagnostics_endpoint():
    """Verify database tables, constraints, indexes, migrations, and pool telemetry (local dev or admin token only)."""
    return await asyncio.to_thread(verify_database_schema)


@app.get("/api/diagnostics/rate-limiter", dependencies=[Depends(_require_diagnostics_access)])
async def get_rate_limiter_endpoint():
    """Return Upstox multi-window rate limiter status and quotas (local dev or admin token only)."""
    return default_rate_limiter.get_stats()


@app.post("/api/backtest/sensitivity", response_model=SensitivityResult)
async def backtest_sensitivity_endpoint(req: SensitivityRequest) -> SensitivityResult:
    strat = await asyncio.to_thread(get_strategy, req.strategy_id)
    if strat is None:
        raise HTTPException(status_code=404, detail="Strategy not found")

    if config.MARKET_DATA_MODE == "upstox" and not req.instrument_key.startswith("DEMO:"):
        try:
            instrument = await _call_upstox("aresolve_instrument", "resolve_instrument", req.instrument_key)
            symbol = instrument.symbol
        except UpstoxProviderError as exc:
            raise _map_provider_error(exc) from exc
    else:
        inst_dict = get_instrument(req.instrument_key if req.instrument_key in INSTRUMENTS else "DEMO:NIFTY50")
        symbol = inst_dict["symbol"]

    base_params = dict(strat["parameters"])
    st_lower = (strat["strategy_type"] or "").lower()
    sim_timeframe: Interval = req.timeframe
    sens_setup_candles = None
    if st_lower in _MTF_ORB_TYPES:
        setup_tf = req.timeframe if req.timeframe in VALID_SETUP_TIMEFRAMES else base_params.get("setup_timeframe", "15m")
        entry_tf = base_params.get("entry_timeframe") or DEFAULT_CONFIRMATION_MAPPING.get(setup_tf, "5m")
        base_params["setup_timeframe"] = setup_tf
        base_params["entry_timeframe"] = entry_tf
        sim_timeframe = entry_tf
        sens_setup_candles, _ = await get_historical_candles_coalesced(
            req.instrument_key, setup_tf, req.start_date, req.end_date, upstox_client=upstox_client,
        )

    candles, _ = await get_historical_candles_coalesced(
        req.instrument_key, sim_timeframe, req.start_date, req.end_date, upstox_client=upstox_client,
    )
    if not candles:
        raise HTTPException(status_code=422, detail="No candles returned for the requested instrument and date range.")

    sens_range_tf = _get_orb_range_timeframe(strat["strategy_type"], base_params, sim_timeframe)
    sens_range_candles = None
    if sens_range_tf is not None:
        sens_range_candles, _ = await get_historical_candles_coalesced(
            req.instrument_key, sens_range_tf, req.start_date, req.end_date, upstox_client=upstox_client,
        )

    p1_name = req.sweep_param1.parameter_name
    p2_name = req.sweep_param2.parameter_name if req.sweep_param2 else None

    def _run_sweep() -> list[SensitivityCell]:
        matrix: list[SensitivityCell] = []
        for v1 in req.sweep_param1.values:
            if req.sweep_param2:
                for v2 in req.sweep_param2.values:
                    test_params = dict(base_params)
                    test_params[p1_name] = v1
                    test_params[p2_name] = v2
                    eng = get_strategy_engine(strat["strategy_type"], test_params)
                    res = run_backtest_simulation(
                        strategy=eng,
                        strategy_id=strat["id"],
                        strategy_name=strat["name"],
                        strategy_version=strat["version"],
                        instrument_key=req.instrument_key,
                        symbol=symbol,
                        timeframe=sim_timeframe,
                        start_date=req.start_date,
                        end_date=req.end_date,
                        candles=candles,
                        setup_candles=sens_setup_candles,
                        range_candles=sens_range_candles,
                        config=req.config,
                    )
                    matrix.append(
                        SensitivityCell(
                            param1_value=v1,
                            param2_value=v2,
                            net_pnl=res.metrics.net_pnl,
                            profit_factor=res.metrics.profit_factor,
                            win_rate_pct=res.metrics.win_rate_pct,
                            total_trades=res.metrics.total_trades,
                            max_drawdown_pct=res.metrics.max_drawdown_pct,
                        )
                    )
            else:
                test_params = dict(base_params)
                test_params[p1_name] = v1
                eng = get_strategy_engine(strat["strategy_type"], test_params)
                res = run_backtest_simulation(
                    strategy=eng,
                    strategy_id=strat["id"],
                    strategy_name=strat["name"],
                    strategy_version=strat["version"],
                    instrument_key=req.instrument_key,
                    symbol=symbol,
                    timeframe=sim_timeframe,
                    start_date=req.start_date,
                    end_date=req.end_date,
                    candles=candles,
                    setup_candles=sens_setup_candles,
                    range_candles=sens_range_candles,
                    config=req.config,
                )
                matrix.append(
                    SensitivityCell(
                        param1_value=v1,
                        param2_value=None,
                        net_pnl=res.metrics.net_pnl,
                        profit_factor=res.metrics.profit_factor,
                        win_rate_pct=res.metrics.win_rate_pct,
                        total_trades=res.metrics.total_trades,
                        max_drawdown_pct=res.metrics.max_drawdown_pct,
                    )
                )
        return matrix

    async with _get_backtest_worker_semaphore():
        matrix = await asyncio.to_thread(_run_sweep)

    return SensitivityResult(param1_name=p1_name, param2_name=p2_name, matrix=matrix)


@app.post("/api/backtest/walk-forward", response_model=WalkForwardResult)
async def backtest_walk_forward_endpoint(req: WalkForwardRequest) -> WalkForwardResult:
    strat = await asyncio.to_thread(get_strategy, req.strategy_id)
    if strat is None:
        raise HTTPException(status_code=404, detail="Strategy not found")

    if config.MARKET_DATA_MODE == "upstox" and not req.instrument_key.startswith("DEMO:"):
        try:
            instrument = await _call_upstox("aresolve_instrument", "resolve_instrument", req.instrument_key)
            symbol = instrument.symbol
        except UpstoxProviderError as exc:
            raise _map_provider_error(exc) from exc
    else:
        inst_dict = get_instrument(req.instrument_key if req.instrument_key in INSTRUMENTS else "DEMO:NIFTY50")
        symbol = inst_dict["symbol"]

    wf_params = dict(strat["parameters"])
    st_lower = (strat["strategy_type"] or "").lower()
    sim_timeframe: Interval = req.timeframe
    train_setup_candles = None
    test_setup_candles = None
    if st_lower in _MTF_ORB_TYPES:
        setup_tf = req.timeframe if req.timeframe in VALID_SETUP_TIMEFRAMES else wf_params.get("setup_timeframe", "15m")
        entry_tf = wf_params.get("entry_timeframe") or DEFAULT_CONFIRMATION_MAPPING.get(setup_tf, "5m")
        wf_params["setup_timeframe"] = setup_tf
        wf_params["entry_timeframe"] = entry_tf
        sim_timeframe = entry_tf
        (train_setup_candles, _), (test_setup_candles, _) = await _gather_cancelling_siblings(
            get_historical_candles_coalesced(
                req.instrument_key, setup_tf, req.train_start_date, req.train_end_date, upstox_client=upstox_client,
            ),
            get_historical_candles_coalesced(
                req.instrument_key, setup_tf, req.test_start_date, req.test_end_date, upstox_client=upstox_client,
            ),
        )

    (train_candles, _), (test_candles, _) = await _gather_cancelling_siblings(
        get_historical_candles_coalesced(
            req.instrument_key, sim_timeframe, req.train_start_date, req.train_end_date, upstox_client=upstox_client,
        ),
        get_historical_candles_coalesced(
            req.instrument_key, sim_timeframe, req.test_start_date, req.test_end_date, upstox_client=upstox_client,
        ),
    )

    if not train_candles or not test_candles:
        raise HTTPException(status_code=422, detail="Insufficient candles returned for walk-forward training/test periods.")

    wf_range_tf = _get_orb_range_timeframe(strat["strategy_type"], wf_params, sim_timeframe)
    train_range_candles = None
    test_range_candles = None
    if wf_range_tf is not None:
        (train_range_candles, _), (test_range_candles, _) = await _gather_cancelling_siblings(
            get_historical_candles_coalesced(
                req.instrument_key, wf_range_tf, req.train_start_date, req.train_end_date, upstox_client=upstox_client,
            ),
            get_historical_candles_coalesced(
                req.instrument_key, wf_range_tf, req.test_start_date, req.test_end_date, upstox_client=upstox_client,
            ),
        )

    def _run_walk_forward() -> tuple[BacktestRunOut, BacktestRunOut]:
        in_eng = get_strategy_engine(strat["strategy_type"], wf_params)
        in_res = run_backtest_simulation(
            strategy=in_eng,
            strategy_id=strat["id"],
            strategy_name=strat["name"],
            strategy_version=strat["version"],
            instrument_key=req.instrument_key,
            symbol=symbol,
            timeframe=sim_timeframe,
            start_date=req.train_start_date,
            end_date=req.train_end_date,
            candles=train_candles,
            setup_candles=train_setup_candles,
            range_candles=train_range_candles,
            config=req.config,
        )
        out_eng = get_strategy_engine(strat["strategy_type"], wf_params)
        out_res = run_backtest_simulation(
            strategy=out_eng,
            strategy_id=strat["id"],
            strategy_name=strat["name"],
            strategy_version=strat["version"],
            instrument_key=req.instrument_key,
            symbol=symbol,
            timeframe=sim_timeframe,
            start_date=req.test_start_date,
            end_date=req.test_end_date,
            candles=test_candles,
            setup_candles=test_setup_candles,
            range_candles=test_range_candles,
            config=req.config,
        )
        return in_res, out_res

    async with _get_backtest_worker_semaphore():
        in_sample, out_of_sample = await asyncio.to_thread(_run_walk_forward)

    # Walk-forward efficiency ratio (Out-of-sample annualized return vs In-sample)
    in_ret = in_sample.metrics.total_return_pct
    out_ret = out_of_sample.metrics.total_return_pct
    eff_ratio = round(out_ret / in_ret, 2) if in_ret > 0 else 0.0

    overfit = eff_ratio < 0.5 or (out_sample_loss := out_of_sample.metrics.net_pnl < 0)
    warning_reason = None
    if overfit:
        warning_reason = "Out-of-sample performance drops significantly compared to in-sample training period (Walk-forward efficiency < 50%)."

    return WalkForwardResult(
        in_sample=in_sample,
        out_of_sample=out_of_sample,
        efficiency_ratio=eff_ratio,
        overfitting_warning=overfit,
        warning_reason=warning_reason,
    )


@app.get("/api/data/coverage", response_model=DataCoverageOut)
def data_coverage_endpoint(
    instrument_key: str = "NSE_INDEX|Nifty 50",
    interval: Interval = "1m",
) -> DataCoverageOut:
    has_vol = not ("INDEX" in instrument_key.upper())
    symbol = "NIFTY 50" if "NIFTY 50" in instrument_key else instrument_key
    # Check cached candles
    candles = get_cached_candles(
        instrument_key,
        interval,
        datetime(2020, 1, 1, tzinfo=timezone.utc),
        datetime(2030, 1, 1, tzinfo=timezone.utc),
    )
    if candles:
        earliest = datetime.fromtimestamp(candles[0]["time"], tz=timezone.utc).astimezone(IST).date()
        latest = datetime.fromtimestamp(candles[-1]["time"], tz=timezone.utc).astimezone(IST).date()
        return DataCoverageOut(
            instrument_key=instrument_key,
            symbol=symbol,
            interval=interval,
            earliest_candle_date=earliest,
            latest_candle_date=latest,
            total_candles_cached=len(candles),
            has_meaningful_volume=has_vol,
        )
    return DataCoverageOut(
        instrument_key=instrument_key,
        symbol=symbol,
        interval=interval,
        has_meaningful_volume=has_vol,
    )


# ============================================================================
# Live Market Data WebSocket Bridge (Feed V3)
# ============================================================================

RECONNECT_BASE_SECONDS = 1.0
RECONNECT_MAX_SECONDS = 30.0
RECONNECT_JITTER_FRACTION = 0.20
UPSTREAM_ACTIVE_IDLE_TIMEOUT_SECONDS = 60.0
RECONCILIATION_COOLDOWN_SECONDS = 60.0
_last_reconciliation_at: dict[tuple[str, str], float] = {}


async def _send_json(websocket: WebSocket, payload: dict, send_lock: asyncio.Lock | None = None) -> None:
    try:
        if send_lock is None:
            await websocket.send_json(payload)
            return
        async with send_lock:
            await websocket.send_json(payload)
    except (WebSocketDisconnect, RuntimeError):
        pass


async def _safe_close_ws(websocket: WebSocket, code: int = 1000) -> None:
    """Close a WebSocket cleanly, ignoring already-closed/disconnected sockets."""
    try:
        await websocket.close(code=code)
    except Exception:
        pass


def reconnect_delay(attempt: int, *, random_value: float | None = None) -> float:
    attempt = max(1, int(attempt))
    base = min(RECONNECT_MAX_SECONDS, RECONNECT_BASE_SECONDS * (2 ** min(attempt - 1, 10)))
    value = random.random() if random_value is None else max(0.0, min(1.0, random_value))
    multiplier = (1.0 - RECONNECT_JITTER_FRACTION) + (2.0 * RECONNECT_JITTER_FRACTION * value)
    return min(RECONNECT_MAX_SECONDS, base * multiplier)


def _build_feed_subscription_frame(instrument_key: str) -> bytes:
    request = {
        "guid": str(uuid4()),
        "method": "sub",
        "data": {"mode": "full", "instrumentKeys": [instrument_key]},
    }
    return json.dumps(request, separators=(",", ":")).encode("utf-8")


async def _wait_for_browser_disconnect(websocket: WebSocket) -> None:
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        return


async def _relay_upstox_frames(
    websocket: WebSocket,
    upstream,
    *,
    instrument_key: str,
    has_meaningful_volume: bool,
    exchange_segment: str,
    send_lock: asyncio.Lock | None = None,
) -> bool:
    saw_live_message = False
    market_open: bool | None = None
    while True:
        try:
            frame = await asyncio.wait_for(
                upstream.recv(), timeout=UPSTREAM_ACTIVE_IDLE_TIMEOUT_SECONDS
            )
        except ConnectionClosed:
            return saw_live_message
        except asyncio.TimeoutError:
            if market_open is True:
                await _send_json(websocket, {
                    "type": "connection_status",
                    "status": "stale",
                    "message": "No Upstox market-data messages arrived for 60 seconds while the exchange reported open; reconnecting the upstream feed.",
                }, send_lock)
                return saw_live_message
            continue

        if not isinstance(frame, bytes):
            logger.warning("Upstox Feed V3 returned a non-binary frame; ignored")
            continue
        try:
            events = decode_feed_response(frame, has_meaningful_volume=has_meaningful_volume)
        except Exception as exc:
            logger.warning("Unable to decode Upstox Feed V3 frame (%s)", type(exc).__name__)
            await _send_json(websocket, {
                "type": "connection_status",
                "status": "error",
                "message": "The Upstox feed message could not be decoded. Check the bundled V3 Protobuf schema against the current official schema.",
            }, send_lock)
            continue
        for event in events:
            if event.get("type") == "market_status":
                segment_status = event.get("segment_status", {}).get(exchange_segment)
                if segment_status == "NORMAL_OPEN":
                    market_open = True
                elif segment_status == "NORMAL_CLOSE":
                    market_open = False
            if event.get("type") == "market_update":
                if event.get("instrument_key") != instrument_key:
                    continue
                if event.get("feed_type") == "live_feed":
                    saw_live_message = True
            await _send_json(websocket, event, send_lock)


async def _emit_history_reconciliation(
    websocket: WebSocket,
    *,
    instrument,
    interval: Interval,
    send_lock: asyncio.Lock | None = None,
) -> None:
    key = (instrument.instrument_key, interval)
    now = time.monotonic()
    previous = _last_reconciliation_at.get(key)
    request_started_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    if previous is not None and now - previous < RECONCILIATION_COOLDOWN_SECONDS:
        remaining = max(1, int(RECONCILIATION_COOLDOWN_SECONDS - (now - previous)))
        await _send_json(websocket, {
            "type": "history_reconciliation",
            "status": "deferred",
            "instrument_key": instrument.instrument_key,
            "interval": interval,
            "session_date": datetime.now(IST).date().isoformat(),
            "request_started_ms": request_started_ms,
            "candles": [],
            "message": f"History reconciliation was deferred to protect the Upstox API; retry is available in about {remaining} seconds.",
        }, send_lock)
        return

    _last_reconciliation_at[key] = now
    try:
        session_date, source, candles, message = await _call_upstox(
            "afetch_intraday_reconciliation", "fetch_intraday_reconciliation", instrument, interval,
        )
        validate_candles(candles)
        if candles:
            try:
                await asyncio.to_thread(upsert_candles, instrument.instrument_key, interval, candles)
            except SQLAlchemyError as exc:
                logger.info("Reconciliation persistence unavailable (%s); keeping in-memory chart continuity", type(exc).__name__)
        await _send_json(websocket, {
            "type": "history_reconciliation",
            "status": "complete" if candles else "empty",
            "instrument_key": instrument.instrument_key,
            "interval": interval,
            "session_date": session_date.isoformat(),
            "source": source,
            "request_started_ms": request_started_ms,
            "completed_at_ms": int(datetime.now(timezone.utc).timestamp() * 1000),
            "candles": candles,
            "message": message or (f"Reconciled {len(candles)} provider candles after reconnect." if candles else "Upstox returned no current-session candles during reconciliation; existing chart data was retained."),
        }, send_lock)
    except UpstoxProviderError as exc:
        logger.warning("Upstox reconnect reconciliation failed (%s)", exc.status_code)
        await _send_json(websocket, {
            "type": "history_reconciliation",
            "status": "error",
            "instrument_key": instrument.instrument_key,
            "interval": interval,
            "session_date": datetime.now(IST).date().isoformat(),
            "request_started_ms": request_started_ms,
            "candles": [],
            "message": f"History reconciliation failed safely: {exc.detail} The live stream will continue; a later reconnect can retry after cooldown.",
        }, send_lock)
    except (ValueError, SQLAlchemyError) as exc:
        logger.warning("History reconciliation processing failed (%s)", type(exc).__name__)
        await _send_json(websocket, {
            "type": "history_reconciliation",
            "status": "error",
            "instrument_key": instrument.instrument_key,
            "interval": interval,
            "session_date": datetime.now(IST).date().isoformat(),
            "request_started_ms": request_started_ms,
            "candles": [],
            "message": "History reconciliation data could not be validated or stored. Existing chart data was retained.",
        }, send_lock)


async def _run_upstream_session(
    websocket: WebSocket,
    browser_disconnect_task: asyncio.Task,
    *,
    instrument,
    interval: Interval,
    is_reconnect: bool,
    send_lock: asyncio.Lock,
) -> tuple[bool, bool, float]:
    authorized_url = await _call_upstox("aauthorize_market_feed", "authorize_market_feed")
    started = time.monotonic()
    async with websocket_connect(
        authorized_url,
        open_timeout=15,
        close_timeout=5,
        ping_interval=20,
        ping_timeout=20,
        max_size=None,
        proxy=None,
    ) as upstream:
        await upstream.send(_build_feed_subscription_frame(instrument.instrument_key))
        await _send_json(websocket, {
            "type": "connection_status",
            "status": "connected",
            "message": "Upstox Feed V3 connected; waiting for provider market messages." if not is_reconnect else "Upstox Feed V3 reconnected; waiting for messages and reconciling recent history.",
            "instrument_key": instrument.instrument_key,
            "interval": interval,
        }, send_lock)
        relay_task = asyncio.create_task(_relay_upstox_frames(
            websocket,
            upstream,
            instrument_key=instrument.instrument_key,
            has_meaningful_volume=instrument.has_meaningful_volume,
            exchange_segment="NSE_INDEX" if instrument.segment == "INDEX" else "NSE_EQ",
            send_lock=send_lock,
        ))
        reconcile_task = asyncio.create_task(_emit_history_reconciliation(
            websocket, instrument=instrument, interval=interval, send_lock=send_lock
        )) if is_reconnect else None
        try:
            while True:
                watched = {browser_disconnect_task, relay_task}
                if reconcile_task is not None:
                    watched.add(reconcile_task)
                done, _ = await asyncio.wait(watched, return_when=asyncio.FIRST_COMPLETED)
                if browser_disconnect_task in done:
                    return False, True, time.monotonic() - started
                if reconcile_task is not None and reconcile_task in done:
                    try:
                        reconcile_task.result()
                    except Exception as exc:
                        logger.warning("Reconciliation event delivery failed (%s)", type(exc).__name__)
                    reconcile_task = None
                    continue
                if relay_task in done:
                    saw_live = False
                    try:
                        saw_live = bool(relay_task.result())
                    except (ConnectionClosed, OSError, TimeoutError, asyncio.TimeoutError):
                        raise
                    return saw_live, False, time.monotonic() - started
        finally:
            for task in (relay_task, reconcile_task):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(*(task for task in (relay_task, reconcile_task) if task is not None), return_exceptions=True)


async def _wait_before_reconnect(browser_disconnect_task: asyncio.Task, delay_seconds: float) -> bool:
    try:
        await asyncio.wait_for(asyncio.shield(browser_disconnect_task), timeout=delay_seconds)
        return True
    except asyncio.TimeoutError:
        return browser_disconnect_task.done()
    except WebSocketDisconnect:
        return True


@app.websocket("/ws/market")
async def market_stream(websocket: WebSocket) -> None:
    await websocket.accept()
    send_lock = asyncio.Lock()
    instrument_key = (websocket.query_params.get("instrument_key") or "").strip()
    interval_value = (websocket.query_params.get("interval") or "1m").strip()
    await _send_json(websocket, {"type": "connection_status", "status": "connecting", "message": "Preparing Upstox Feed V3…"})

    if not instrument_key or len(instrument_key) > 120:
        await _send_json(websocket, {"type": "connection_status", "status": "error", "message": "Missing or invalid instrument_key query parameter."}, send_lock)
        await _safe_close_ws(websocket, code=1008)
        return
    if instrument_key.startswith("DEMO:") or instrument_key.startswith("GLOBAL_INDEX|"):
        await _send_json(
            websocket,
            {
                "type": "connection_status",
                "status": "disconnected",
                "message": "Synthetic demo and global index instruments do not use the Upstox live stream.",
            },
            send_lock,
        )
        await _safe_close_ws(websocket, code=1000)
        return

    if config.MARKET_DATA_MODE != "upstox":
        await _send_json(websocket, {"type": "connection_status", "status": "error", "message": "Live feed is available only when MARKET_DATA_MODE=upstox."}, send_lock)
        await _safe_close_ws(websocket, code=1008)
        return
    if interval_value not in INTERVAL_TO_MINUTES:
        await _send_json(websocket, {"type": "connection_status", "status": "error", "message": "Unsupported chart interval."}, send_lock)
        await _safe_close_ws(websocket, code=1008)
        return
    if not upstox_client.configured:
        await _send_json(websocket, {"type": "connection_status", "status": "auth_failed", "message": "Analytics Token is missing. Configure UPSTOX_ACCESS_TOKEN in backend/.env and restart FastAPI."}, send_lock)
        await _safe_close_ws(websocket, code=1008)
        return

    try:
        instrument = await _call_upstox("aresolve_instrument", "resolve_instrument", instrument_key)
    except UpstoxProviderError as exc:
        status = "auth_failed" if exc.status_code == 401 else "error"
        await _send_json(websocket, {"type": "connection_status", "status": status, "message": exc.detail})
        await _safe_close_ws(websocket, code=1008)
        return

    browser_disconnect_task = asyncio.create_task(_wait_for_browser_disconnect(websocket))
    attempt = 0
    try:
        while not browser_disconnect_task.done():
            is_reconnect = attempt > 0
            try:
                saw_live, browser_disconnected, duration = await _run_upstream_session(
                    websocket,
                    browser_disconnect_task,
                    instrument=instrument,
                    interval=interval_value,  # type: ignore[arg-type]
                    is_reconnect=is_reconnect,
                    send_lock=send_lock,
                )
                if browser_disconnected:
                    break
                logger.warning("Upstox Feed V3 disconnected after %.1fs (live_messages=%s)", duration, saw_live)
                attempt = 0 if duration >= 30.0 else attempt + 1
                reason = "Upstox feed closed the connection."
                rate_limited = False
            except UpstoxProviderError as exc:
                reason = exc.detail
                rate_limited = exc.status_code == 429
                if exc.status_code in (401, 404, 503):
                    status = "auth_failed" if exc.status_code in (401, 503) else "error"
                    await _send_json(websocket, {"type": "connection_status", "status": status, "message": reason})
                    break
                attempt += 1
            except InvalidStatus as exc:
                status_code = getattr(getattr(exc, "response", None), "status_code", None)
                if status_code in (401, 403):
                    await _send_json(websocket, {"type": "connection_status", "status": "auth_failed", "message": "Upstox rejected the live-feed WebSocket handshake. Verify Analytics Token and Feed V3 entitlement."})
                    break
                reason = "Upstox Feed V3 WebSocket handshake failed; retrying with backoff."
                rate_limited = status_code == 429
                attempt += 1
            except (ConnectionClosed, OSError, TimeoutError, asyncio.TimeoutError) as exc:
                if browser_disconnect_task.done():
                    break
                logger.warning("Upstox Feed V3 transport ended (%s)", type(exc).__name__)
                reason = "Upstox live feed disconnected or stopped sending updates while the exchange was open."
                rate_limited = False
                attempt += 1
            except WebSocketDisconnect:
                break
            except Exception as exc:
                if browser_disconnect_task.done():
                    break
                logger.warning("Upstox Feed V3 session failed (%s)", type(exc).__name__)
                reason = "The Upstox feed session failed unexpectedly; retrying safely. Check sanitized backend logs."
                rate_limited = False
                attempt += 1

            if browser_disconnect_task.done():
                break
            delay = reconnect_delay(max(1, attempt))
            if rate_limited:
                cooldown_remaining = getattr(upstox_client, "rate_limit_cooldown_remaining", 0.0)
                delay = max(delay, float(cooldown_remaining) + 1.0, 65.0)
            await _send_json(websocket, {
                "type": "connection_status",
                "status": "reconnecting",
                "message": f"{reason} Retrying in {int(delay)} seconds (attempt {attempt}); REST retries are rate-limited.",
                "retry_in_seconds": int(delay),
                "attempt": attempt,
            })
            if await _wait_before_reconnect(browser_disconnect_task, delay):
                break
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        if not browser_disconnect_task.done():
            logger.warning("Market stream controller failed (%s)", type(exc).__name__)
            try:
                await _send_json(websocket, {"type": "connection_status", "status": "error", "message": "Market stream controller encountered an unexpected error; chart data remains unchanged."})
            except Exception:
                pass
    finally:
        if not browser_disconnect_task.done():
            browser_disconnect_task.cancel()
        await asyncio.gather(browser_disconnect_task, return_exceptions=True)
        await _safe_close_ws(websocket)
