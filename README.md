# Market Lab — Track B

A local-first React chart workstation for Indian-market instruments. The project now supports two explicit backend-selected modes:

- **Demo mode (`MARKET_DATA_MODE=demo`)** — deterministic synthetic candles and illustrative levels for UI development. Never real market prices.
- **Upstox history mode (`MARKET_DATA_MODE=upstox`)** — read-only candles from the official Upstox Historical Candle Data V3 / Intraday Candle Data V3 APIs. The current implementation includes a first Upstox Feed V3 WebSocket/Protobuf slice for provider status, last price and one-minute OHLC updates. The feed bridge now reconnects with bounded exponential backoff, monitors active-session idle periods, and reconciles a recent overlapping REST snapshot after reconnect with request cooldowns. Real-data session-level calculations, strategy signals, and orders remain out of scope.

The browser talks only to FastAPI. The Upstox token is read from `backend/.env` and is never sent to the frontend, included in a URL, or returned in API responses.

## Stack

- React + TypeScript + Vite
- TradingView Lightweight Charts v5
- Python + FastAPI
- PostgreSQL via SQLAlchemy, with a local Podman/Docker Compose service
- `pytest` backend tests

## Run locally on Windows

### 1. Start PostgreSQL (Podman)

From the project root:

```powershell
Copy-Item .env.example .env -ErrorAction SilentlyContinue
podman machine start
podman compose up -d db
podman compose ps
```

Wait until `marketlab-postgres` is running/healthy. If the Podman machine is already running, the start command may say so. The Compose database binds only to `127.0.0.1:5432`. Local development credentials in the root `.env.example` are not for a deployed environment.

### 2. Start the FastAPI backend

```powershell
cd backend
```

The Python executable installed on your Windows machine may not be on PATH. If `python` and `py` do not work, use the full Python executable path you confirmed when creating `.venv`; after the environment exists, run:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Keep this terminal running. The application can serve demo fixtures if PostgreSQL is unavailable, but persistence will be disabled and the health endpoint will report that state.

### 3. Start the React frontend

In another PowerShell terminal:

```powershell
cd frontend
npm install
npm run dev
```

If this project inherits an unavailable internal npm registry, you can run the install using the public registry for this command only:

```powershell
npm install --registry=https://registry.npmjs.org/
```

Open the local URL printed by Vite, usually `http://127.0.0.1:5173/`. Vite proxies `/api` requests and `/ws` WebSocket upgrades to FastAPI at `http://127.0.0.1:8000`.

## Enable Upstox historical candles

Do this only on the machine running the backend. **Never paste the token into chat, frontend code, terminal commands, source control, screenshots, or logs.**

1. Sign in to Upstox and open the official [Developer Apps](https://account.upstox.com/developer/apps) page.
2. Open the **Analytics** tab and create an **Analytics Token**. Upstox documents this as read-only, free, valid for one year, and usable for supported historical-data and WebSocket APIs. The token cannot place or modify orders.
3. Open `backend/.env` locally. If it doesn't exist yet, copy `backend/.env.example` to `backend/.env`.
4. Change the mode to `upstox` and enter the token locally:

   ```dotenv
   MARKET_DATA_MODE=upstox
   UPSTOX_ACCESS_TOKEN=your_token_value_here
   ```

   Replace the placeholder with the value copied from Upstox; don't add quotes unless your token actually contains them. This file is ignored by Git.
5. Restart FastAPI so it reloads the environment.
6. Refresh the app. It fetches supported NSE instruments from Upstox's current official BOD NSE JSON instrument master, caches the resolved list in memory for up to six hours, and prioritizes NIFTY 50 when found. Instrument keys are obtained from the downloaded master rather than hardcoded. The selectable list also includes additional NSE indices and selected NSE equities where present in that master.

The application does not automatically fall back to demo candles when `MARKET_DATA_MODE=upstox` is selected. Missing/invalid credentials or provider failures are shown as errors rather than making fixtures look real.

### Historical API behaviour

- Current IST date: uses the documented V3 intraday candle endpoint for the selected interval.
- A past date: uses V3 Historical Candle Data with a one-day `from_date`/`to_date` range.
- If the app is opened with no explicit date and Upstox returns no current-session candles, it checks recent weekdays and displays the latest session for which Upstox returns candles. The returned session date and explanatory message identify that fallback. No candles are fabricated for holidays or gaps.
- Minute intervals available in the UI are 1m, 3m, 5m, 15m and 30m; these map to Upstox's `minutes` unit and numeric interval.
- Timestamps are parsed as timezone-aware ISO datetimes, normalized to Unix seconds, sorted oldest-to-newest, and deduplicated. OHLC validation runs before display.
- Index volume is omitted even when the API supplies a numeric field because index values do not represent traded share volume. Equity volume is retained when returned by the provider.
- Historical candles are upserted into PostgreSQL if it is available. Persistence failure doesn't fabricate replacement candles or prevent a provider response from being displayed.
- Real-data levels are intentionally suppressed in this milestone. Demo PDH/PDL/PWH/PWL/previous close/opening range values are never shown alongside Upstox candles; accurate real-data levels are a later milestone.
- REST historical data is not a WebSocket and should not be labelled live. No simulated pulse runs on Upstox data.

## API request volume, rate limiting, and supported deployment

- **Supported deployment configuration**: Run FastAPI/Uvicorn as a **single backend worker process** (`uvicorn app.main:app --host 127.0.0.1 --port 8000`, i.e., `--workers 1`, the Uvicorn default). In-process sliding-window rate limits, L1 memory cache (`_L1_CACHE`), single-flight request coalescing (`_inflight_entries`), WebSocket reconciliation cooldowns, and observability counters are process-local.
- **Multi-window rate limiter & multi-process budget**: Within the single worker process, authenticated Upstox REST requests are paced across three sliding windows against official Upstox ceilings (`50 req/s`, `500 req/m`, `2,000 req/30m`):
  - `10 req/s` (20% of official `50 req/s` — 80% headroom)
  - `250 req/m` (50% of official `500 req/m` — 50% headroom)
  - `1,000 req/30m` (50% of official `2,000 req/30m` — 50% headroom)
  If `W` independent backend worker processes were started without changing per-worker defaults, the combined worst-case request ceiling would scale linearly to `(10W req/s, 250W req/m, 1000W req/30m)`. At `W = 2`, `(20 req/s, 500 req/m, 2000 req/30m)` reaches **100%** of the official 1-minute and 30-minute limits with **zero safety headroom**; at `W >= 3`, combined traffic can exceed official Upstox quotas. Do not run `--workers > 1` without dividing per-worker quotas by `W` or introducing a shared PostgreSQL transactional lock + request-log table.
- Normal live updates are WebSocket messages; they do not trigger a historical REST request per tick.
- Historical candle ranges are cached in a two-tier cache: L1 in-memory (`15s` TTL for active current-day ranges, `3600s` TTL for finalized historical ranges) and L2 PostgreSQL (`chart_candles` + verified `candle_cache_ranges` for finalized historical dates).
- HTTP 429 triggers bounded exponential backoff with jitter (respecting `Retry-After` up to 60 seconds, maximum 3 retries) and sets a process-wide cooldown during which new upstream requests wait or fail fast without hammering Upstox.
- Reconnect delay starts around one second, grows exponentially to a 30-second cap with jitter, and waits at least 65 seconds after a 429. It stops retries on permanent authentication/instrument errors.
- Reconnect gap repair fetches one intraday snapshot only after the upstream connection is restored and no more than once per instrument/interval per 60 seconds. It validates and upserts provider candles; failed/empty reconciliation leaves the chart intact.
- Diagnostic endpoints (`/api/diagnostics/metrics`, `/api/diagnostics/schema`, `/api/diagnostics/rate-limiter`) are restricted to local development loopback requests (`127.0.0.1` / `::1`) or authenticated administrative requests presenting `X-Diagnostics-Token` when `DIAGNOSTICS_ADMIN_TOKEN` is configured, and are disabled by default when `APP_ENV` is not a local/development/test environment.

## API endpoints

- `GET /api/health` — backend mode, database status, and whether Upstox token configuration is present. Does not return the token.
- `GET /api/instruments` — demo instrument aliases in demo mode; current-master-resolved NSE instruments in Upstox mode.
- `GET /api/chart/history?instrument_key=...&interval=1m` — demo fixtures or read-only Upstox historical/intraday candle data, depending on backend mode.
- `GET /api/chart/levels?instrument_key=...` — illustrative levels in demo mode; an explicit not-available response in Upstox mode until the session-level milestone.
- `WS /ws/market?instrument_key=...&interval=1m` — browser-to-backend normalized feed bridge. All Upstox authorization and Protobuf decoding stays server-side.
- `GET /docs` — interactive FastAPI API documentation.

Candle API times are **Unix epoch seconds** representing each candle's start time. Session semantics use `Asia/Kolkata`.

## Verify tests and builds

Backend:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -q
```

Frontend:

```powershell
cd frontend
npm run typecheck
npm run build
```

## Security, licensing and scope

- Keep the Analytics Token only in `backend/.env`. Never put it in any `VITE_*` variable; browser code must not call Upstox directly.
- `.env` and `backend/.env` are Git-ignored. `.env.example` files contain placeholders only.
- The Analytics Token is read-only. This application has no order routes, no order UI, no strategy rules, and no emitted BUY/SELL events.
- Use broker/exchange data only in accordance with the current Upstox/NSE permissions and applicable data policy. This project is for personal local charting; do not redistribute the feed.
- Upstox Feed V3 uses a backend-only authorized WebSocket URL and binary Protobuf subscription/data frames. The browser connects only to `/ws/market`; the one-use upstream URL and Analytics Token remain in FastAPI.
- Feed status is based on decoded provider messages, not the browser socket alone. The initial snapshot does not by itself label the feed live; the UI waits for `live_feed` data and marks it stale after 15 seconds without provider updates. Feed V3 itself remains the data path; REST is not polled per tick.
- The live slice updates the displayed LTP and merges provider `I1` OHLC into the selected chart bucket. After reconnect, a current-session historical snapshot can fill gaps/revisions. Overlapping REST history is limited to one request per instrument/interval per 60 seconds; an empty or failed reconciliation preserves the existing chart. For aggregated intervals, volume stays unknown rather than fabricated. No flat candles are fabricated.
- The backend owns one upstream connection at a time per browser stream and retries transient failures with 1–30 second exponential backoff plus jitter. Permanent authentication/instrument failures stop automatic retries until configuration or selection changes. When the exchange reports open, 60 seconds without application market messages triggers reconnect; an exchange-reported closed session does not reconnect merely because prices are quiet.
- The full current Upstox schema is retained under `backend/app/providers/proto/MarketDataFeedV3.proto`; a dynamic descriptor decodes the fields used by this application without requiring `protoc` to be installed on Windows.

## Official documentation checked for Milestones 2–4

- [Upstox Analytics Token](https://upstox.com/developer/api-documentation/analytics-token/)
- [Upstox Historical Candle Data V3](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/)
- [Upstox Intraday Candle Data V3](https://upstox.com/developer/api-documentation/v3/get-intra-day-candle-data/)
- [Upstox Market Data Feed V3](https://upstox.com/developer/api-documentation/v3/get-market-data-feed/)
- [Upstox Market Data Feed Authorize V3](https://upstox.com/developer/api-documentation/get-market-data-feed-authorize-v3/)
- [Upstox API rate limits](https://upstox.com/developer/api-documentation/rate-limiting/)
- [Official Upstox Python V3 Protobuf schema and example](https://github.com/upstox/upstox-python/tree/master/examples/websocket/market_data/v3)
- [Upstox instruments / BOD instrument master](https://upstox.com/developer/api-documentation/instruments/)
- [TradingView Lightweight Charts v5 documentation](https://tradingview.github.io/lightweight-charts/docs/5.0)
- [NSE data policy](https://www.nseindia.com/static/market-data/nse-data-policy)
