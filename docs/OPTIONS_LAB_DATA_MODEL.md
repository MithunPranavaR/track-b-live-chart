# Market Lab — Options Lab Data Model & Schema

## 1. Relational Database Tables

The Options Lab subsystem uses 7 dedicated relational tables registered in [backend/app/storage/database.py](file:///d:/Repository/track-b-live-chart/backend/app/storage/database.py):

### 1. `option_contracts` (`OptionContractRecord`)
| Column | Type | Description |
| :--- | :--- | :--- |
| `instrument_key` | VARCHAR (PK) | Upstox instrument key (e.g. `NSE_FO\|45240`) |
| `underlying_symbol` | VARCHAR | Underlying ticker (e.g. `NIFTY`, `BANKNIFTY`) |
| `expiry_date` | DATE | Expiration date of the contract |
| `strike_price` | NUMERIC(10, 2) | Option strike price |
| `option_type` | VARCHAR(2) | `CE` or `PE` |
| `lot_size` | INTEGER | Traded contract lot multiplier |
| `tick_size` | NUMERIC(6, 4) | Minimum price variation (`0.05`) |
| `freeze_quantity` | INTEGER | Maximum single-order quantity limit (`1755`) |
| `trading_symbol` | VARCHAR | Full exchange trading symbol |
| `is_expired` | BOOLEAN | Historical expired vs active status |

### 2. `option_expiries` (`OptionExpiryRecord`)
Stores all weekly and monthly expiration calendar schedules resolved from `/v2/expired-instruments/expiries` and `/v2/option/contract`.

### 3. `option_candles` (`OptionCandleRecord`)
High-resolution 1m and 5m OHLCV and open interest time-series candles for individual option contracts:
- `instrument_key`, `timestamp`, `open`, `high`, `low`, `close`, `volume`, `open_interest`

### 4. `option_backtest_runs` (`OptionBacktestRunRecord`)
Audit log and metadata for historical backtests:
- `run_id`, `created_at`, `strategy_name`, `underlying_symbol`, `start_date`, `end_date`, `execution_model`, `initial_capital`, `total_trades`, `win_rate`, `net_pnl`, `max_drawdown`, `sharpe_ratio`, `config_json`, `metrics_json`.

### 5. `option_backtest_trades` (`OptionBacktestTradeRecord`)
Trade-by-trade ledger with option execution details:
- `run_id`, `trade_number`, `instrument_key`, `option_type`, `strike_price`, `entry_time`, `entry_premium`, `exit_time`, `exit_premium`, `quantity`, `gross_pnl`, `total_costs`, `net_pnl`, `exit_reason`, `iv_entry`, `delta_entry`, `mfe_points`, `mae_points`.

---

## 2. API Data Transfer Objects (Pydantic)
Defined in [backend/app/services/options/provider.py](file:///d:/Repository/track-b-live-chart/backend/app/services/options/provider.py):
- `OptionContractOut`: Normalized contract schema.
- `OptionChainQuote`: Unified quote representing both live exchange feed data and normalized historical snapshots.
- `OptionChainStrikeRow`: Paired Call and Put contracts at an individual strike level.
- `OptionChainMatrix`: Complete matrix with underlying spot price, ATM strike, PCR (Put-Call Ratio), and expiration timestamp.
- `OptionBacktestRequest`: Complete parameter input payload for launching an options backtest.
- `OptionBacktestResponse`: Complete backtest output including KPIs, equity curve, trade ledger, and tax audit.
