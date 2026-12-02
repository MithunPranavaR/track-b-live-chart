# Market Lab — Options Lab System Architecture

## 1. Architectural Overview
`Options Lab` is a first-class, isolated institutional options research and backtesting subsystem inside Market Lab (`d:\Repository\track-b-live-chart`). It enables directional strategy evaluation (`EmaPullbackStrategy`, `InverseEmaPullbackStrategy`, `IndiaOrbPdhPdlStrategy`, `OrbVersion2Strategy`, etc.) where underlying index signals trigger actual **long option contract purchases (`BUY CE` / `BUY PE`)** and P&L is computed strictly from **historical option premium candles (`(exit_premium - entry_premium) * quantity - total_costs`)**, never underlying index points.

## 2. Four-Layer Quantitative Separation

```mermaid
flowchart LR
    A["1. Underlying Signal Engine\n(NIFTY 50 Index Candles @ TF_signal)"] --> B["2. Point-in-Time Contract Resolver\n(Expiry, ATM/ITM/OTM, Lot Size, Freeze Qty)"]
    B --> C["3. Option Premium Execution Engine\n(Option Candles @ TF_opt, Next-Bar Open + Slippage)"]
    C --> D["4. Date-Effective NSE Options Cost Engine\n(Brokerage, Sell STT, Exchange, IPFT, SEBI, Stamp, GST)"]
```

1. **Underlying Signal Engine (`backend/app/services/strategies.py`)**:
   - Evaluates existing index strategies on underlying candles without duplicating or mutating strategy code.
2. **Option Contract Selection Engine (`backend/app/services/options/contract_selector.py`)**:
   - Resolves the exact tradable CE/PE contract at signal timestamp `T` using strictly point-in-time information (`expiry_date >= signal_date`, `nearest_weekly` / `next_weekly` / `current_monthly` / `fixed_expiry`, and moneyness `ATM`, `ITM_1`, `ITM_2`, `OTM_1`, `OTM_2`, `STRIKE_OFFSET`, or `TARGET_PREMIUM`).
3. **Option Premium Execution Engine (`backend/app/services/options/backtester.py`)**:
   - Enters on the open of the first option candle strictly after signal close `T`, applies adverse tick/percentage/points slippage rounded to `tick_size` (`₹0.05`), enforces historical `lot_size` (`65`) and `freeze_quantity` (`1755`), and evaluates option-premium stop-loss, target, break-even stop, trailing stop, max loss cap, underlying spot invalidation, and `15:15 IST` intraday square-off.
4. **Date-Effective Options Cost Engine (`backend/app/services/options/cost_model.py`)**:
   - Calculates brokerage (`₹20/order`) and date-effective Indian NSE Options statutory charges on option premium turnover (`0.05%` pre-Apr 2023, `0.0625%` Apr 2023–Sep 2024, `0.10%` Oct 2024–Mar 2026, `0.15%` Apr 2026+ STT on option sell premium).

## 3. Dedicated Database Schema (`backend/app/storage/database.py`)
All Options Lab persistence is isolated in 7 dedicated PostgreSQL tables:
- `option_contracts` (`OptionContractRecord`)
- `option_expiries` (`OptionExpiryRecord`)
- `option_chain_snapshots` (`OptionChainSnapshotRecord`)
- `option_candles` (`OptionCandleRecord`)
- `option_data_jobs` (`OptionDataJobRecord`)
- `option_backtest_runs` (`OptionBacktestRunRecord`)
- `option_backtest_trades` (`OptionBacktestTradeRecord`)

## 4. Greeks & Spread Provenance Rules (`backend/app/services/options/greeks.py`)
- **`LIVE_PROVIDER_GREEKS`**: Direct Greeks (`Delta`, `Gamma`, `Theta`, `Vega`, `IV`, `POP`) and bid/ask depth returned by `GET /v2/option/chain`.
- **`MODELLED_GREEKS`**: Analytical Black-Scholes-Merton implied volatility and Greeks computed for historical backtest trades (because historical option candle records contain OHLCV + OI only, not historical provider Greeks or historical bid/ask quotes).
