# Market Lab — Options Lab UI & UX Guide

## 1. Navigation & Sub-Views (`frontend/src/components/options/OptionsLabWorkspace.tsx`)

`Options Lab` is accessible directly from the primary left navigation rail (`Options Lab`) in `frontend/src/App.tsx` and provides 7 specialized sub-views:

1. **Overview**:
   - Real-time KPI cards (Cached Option Contracts, Tracked Expiries, Cached Option Candles, Saved Option Backtests, Latest Run Net P&L).
   - 4-Layer Quantitative Option-Premium Execution Architecture diagram.
   - Live Upstox Options API & Entitlement Matrix (`200 OK` vs `UDAPI1149` status).
   - Recent Option-Premium Backtest Runs table with one-click Studio inspection and CSV export.
2. **Backtest Studio**:
   - **Left Column**: 7 collapsible parameter sections (`1. Underlying & Strategy`, `2. Expiry & Roll Rules`, `3. Strike & CE/PE Mapping`, `4. Capital & Lot Sizing`, `5. Option Premium Exit Rules`, `6. Slippage & Statutory Tax`, `7. Signal Indicator Params`).
   - **Center Column**: **Dual Synchronized Candlestick Charts** (`lightweight-charts`) — top chart displays the Underlying Index (`NIFTY 50`) candles; bottom chart displays the selected trade's **Option Contract Premium** candles (`e.g. NIFTY 23000 CE 17 NOV 26`) with horizontal `ENTRY`, `SL`, and `TARGET` price lines.
   - **Right Column**: Contract & Fill Inspector showing resolved `trading_symbol`, `instrument_key`, `lot_size` (`65`), `quantity`, `entry_premium`, `exit_premium`, `mfe_premium`, `mae_premium`, `MODELLED_GREEKS` snapshot (`IV%`, `Delta`, `Theta`, `Gamma`, `Vega`), and itemized statutory cost breakdown.
   - **Bottom Multi-Tab Analytics Panel**:
     - `Summary KPIs`
     - `Trade Ledger`
     - `Equity & Drawdown Curve`
     - `Annual & Monthly Breakdown` (Year-by-Year and Month-by-Month toggles)
     - `Cost & Tax Audit` (with live `/v2/charges/brokerage` verification button)
     - `Greeks & IV Ledger`
     - `Data Quality & Skipped`
3. **Option Chain**:
   - Three-part institutional Calls (`CE`) | `STRIKE` (`ATM` badge) | Puts (`PE`) table with `OI`, `Vol`, `IV%`, `Delta`, `Theta`, `Bid/Ask`, `LTP`, `PCR`, and one-click `"Test CE"` / `"Test PE"` buttons that send the strike and expiry directly into `Backtest Studio`.
4. **Contract Explorer**:
   - Filterable and searchable master of all 2,242+ cached option contracts with an embedded historical option premium candlestick chart inspector.
5. **Data Lab**:
   - Bounded historical option candle ingestion job runner (`POST /api/options/data/fetch`), Upstox Plus (`UDAPI1149`) diagnostic probe, and `option_data_jobs` audit log.
6. **Saved Runs**:
   - Full repository of persisted `option_backtest_runs` with one-click reload into Studio and CSV export.
7. **Strategy Comparison**:
   - 4-way synchronized benchmark comparing `EmaPullbackStrategy` vs `InverseEmaPullbackStrategy` and `ATM` vs `ITM_1` vs `OTM_1`.
