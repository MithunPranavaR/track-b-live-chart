# Market Lab — Options Lab API & Upstox Integration Reference

## 1. Upstox Developer APIs Integrated (`backend/app/services/options/provider.py`)

| Upstox Endpoint | Purpose | Live Status & Behavior |
| :--- | :--- | :--- |
| `GET /v2/option/contract` | Retrieves active CE/PE option contracts, strikes, expiries, lot sizes (`65`), tick sizes (`5` paise = `₹0.05`), and freeze quantities (`1755`). | **200 OK** — Normalizes `tick_size` to INR (`₹0.05`) and caches in `option_contracts`. |
| `GET /v2/option/chain` | Retrieves live Put/Call Option Chain with underlying spot price, PCR, bid/ask, OI, volume, and Greeks (`Delta`, `Gamma`, `Theta`, `Vega`, `IV`, `POP`). | **200 OK** — Tagged as `LIVE_PROVIDER_GREEKS` and persisted in `option_chain_snapshots`. |
| `GET /v3/historical-candle/{instrument_key}/{unit}/{step}/{to_date}/{from_date}` | Retrieves historical intraday (`1m`, `3m`, `5m`, `15m`, `30m`) and daily (`1d`) option premium candles for listed option contracts. | **200 OK** — Automatically chunked in 25-day windows to prevent `UDAPI1148` date-range errors; cached in `option_candles`. |
| `GET /v2/charges/brokerage` | Retrieves live Upstox brokerage & statutory charge estimate for reference cross-checking. | **200 OK** — Exposed via `/api/options/charges-preview`. |
| `GET /v2/expired-instruments/expiries` | Retrieves expired historical option expiry dates (Upstox Plus API). | Detects `401 UDAPI1149` (`UPSTOX_PLUS_ENTITLEMENT_REQUIRED`) transparently without fabricating expired contracts. |
| `GET /v2/expired-instruments/option/contract` | Retrieves expired option contract master for a historical expiry date (Upstox Plus API). | Detects `401 UDAPI1149` transparently and caches contracts when entitled. |
| `GET /v2/expired-instruments/historical-candle/{instrument_key}/{interval}/{to_date}/{from_date}` | Retrieves historical candles for expired option contracts (Upstox Plus API). | Detects `401 UDAPI1149` transparently and caches candles when entitled. |

---

## 2. Market Lab `/api/options` REST Endpoints (`backend/app/api/options.py`)

- `GET /api/options/underlyings` — Supported index underlyings (`NIFTY 50`, `BANK NIFTY`, `FIN NIFTY`, `MIDCPNIFTY`), token status, and PostgreSQL coverage summary.
- `GET /api/options/expiries?underlying_key=...` — Active and expired expiries plus Upstox Plus (`UDAPI1149`) entitlement diagnostics.
- `GET /api/options/contracts?underlying_key=...&expiry_date=...&option_type=...` — Cached or live-refreshed option contracts.
- `GET /api/options/expired-contracts?underlying_key=...&expiry_date=...` — Queries Upstox Plus expired option contracts and returns explicit `UDAPI1149` status if unentitled.
- `GET /api/options/chain?underlying_key=...&expiry_date=...` — Live Put/Call option chain with ATM strike detection, PCR, and `LIVE_PROVIDER_GREEKS`.
- `GET /api/options/history?instrument_key=...&interval=5m&start_date=...&end_date=...` — Historical option contract premium OHLCV+OI candles.
- `GET /api/options/charges-preview` — Compares the date-effective historical options cost engine against live Upstox `/v2/charges/brokerage`.
- `GET /api/options/data/coverage` — Coverage summary and recent `option_data_jobs`.
- `POST /api/options/data/fetch` — Bounded historical option candle ingestion job.
- `POST /api/options/backtests/run` — Runs and persists a complete historical option-premium backtest.
- `GET /api/options/backtests` — Lists saved option backtest runs from PostgreSQL.
- `GET /api/options/backtests/{run_id}` — Retrieves full saved option backtest run with trade ledger, equity curve, annual/monthly breakdown, and data quality audit.
- `GET /api/options/backtests/{run_id}/export` — Exports option trade ledger as CSV.
- `POST /api/options/backtests/compare` — Executes synchronized multi-strategy / multi-moneyness option backtest comparisons.
