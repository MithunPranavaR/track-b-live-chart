# Market Lab: Equity Swing Trading Data Model

## Database Schemas & Storage Hierarchy

Swing trading data models utilize a strict `swing_` prefix to guarantee 100% architectural isolation from existing intraday tables (`chart_candles`, `backtest_runs`, `backtest_trades`, `strategies`).

---

## 1. Tables Overview

| Table Name | Primary Key | Description |
|---|---|---|
| `swing_watchlists` | `id` (VARCHAR 64) | User & system watchlist collections |
| `swing_watchlist_items` | `id` (INT Auto) | Stock memberships in watchlists |
| `swing_scans` | `id` (VARCHAR 64) | Historical scan runs, scores & rejections |
| `swing_backtest_runs` | `id` (VARCHAR 64) | Swing portfolio backtest execution runs |
| `swing_paper_orders` | `id` (VARCHAR 64) | Virtual orders placed in paper trading |
| `swing_paper_positions` | `id` (VARCHAR 64) | Open paper holdings & trailing stops |
| `swing_paper_journal` | `id` (VARCHAR 64) | Realized closed trades & cost deductions |

---

## 2. Table Schemas

### `swing_watchlists`
- `id`: VARCHAR(64) PK (e.g. `wl_nifty50`, `wl_momentum`)
- `name`: VARCHAR(120)
- `description`: TEXT
- `created_at`: TIMESTAMP WITH TIME ZONE
- `updated_at`: TIMESTAMP WITH TIME ZONE

### `swing_watchlist_items`
- `id`: INT PK autoincrement
- `watchlist_id`: VARCHAR(64) FK -> `swing_watchlists.id` ON DELETE CASCADE
- `symbol`: VARCHAR(64) (e.g. `RELIANCE`)
- `instrument_key`: VARCHAR(120) (e.g. `NSE_EQ|INE002A01018`)
- `company_name`: VARCHAR(200)
- `added_at`: TIMESTAMP WITH TIME ZONE

### `swing_scans`
- `id`: VARCHAR(64) PK
- `scan_time`: INT (Unix epoch seconds)
- `universe`: VARCHAR(64)
- `market_regime`: VARCHAR(32) (`BULLISH`, `NEUTRAL`, `BEARISH`)
- `total_scanned`: INT
- `qualified_count`: INT
- `disqualified_count`: INT
- `signals_json`: TEXT (JSON serialized list of `SwingSignal`)
- `disqualified_json`: TEXT (JSON serialized rejection audit)
- `created_at`: TIMESTAMP WITH TIME ZONE

### `swing_backtest_runs`
- `id`: VARCHAR(64) PK
- `strategy_id`: VARCHAR(64)
- `universe`: VARCHAR(64)
- `start_date`: VARCHAR(32)
- `end_date`: VARCHAR(32)
- `initial_capital`: DOUBLE PRECISION
- `ending_capital`: DOUBLE PRECISION
- `net_pnl`: DOUBLE PRECISION
- `return_pct`: DOUBLE PRECISION
- `win_rate`: DOUBLE PRECISION
- `profit_factor`: DOUBLE PRECISION
- `max_drawdown_pct`: DOUBLE PRECISION
- `max_drawdown_inr`: DOUBLE PRECISION
- `sharpe_ratio`: DOUBLE PRECISION
- `expectancy_inr`: DOUBLE PRECISION
- `expectancy_r`: DOUBLE PRECISION
- `total_trades`: INT
- `winning_trades`: INT
- `losing_trades`: INT
- `total_costs`: DOUBLE PRECISION
- `metrics_json`: TEXT
- `equity_curve_json`: TEXT
- `trades_json`: TEXT
- `created_at`: TIMESTAMP WITH TIME ZONE

### `swing_paper_orders`
- `id`: VARCHAR(64) PK
- `symbol`: VARCHAR(64)
- `instrument_key`: VARCHAR(120)
- `action`: VARCHAR(16) (`BUY`, `SELL`)
- `order_type`: VARCHAR(16) (`MARKET`, `LIMIT`)
- `quantity`: INT
- `requested_price`: DOUBLE PRECISION
- `filled_price`: DOUBLE PRECISION
- `stop_loss`: DOUBLE PRECISION
- `target_price`: DOUBLE PRECISION
- `status`: VARCHAR(32) (`PENDING`, `FILLED`, `CANCELLED`, `REJECTED`)
- `strategy_id`: VARCHAR(64)
- `notes`: TEXT
- `created_at`: TIMESTAMP WITH TIME ZONE

### `swing_paper_positions`
- `id`: VARCHAR(64) PK
- `symbol`: VARCHAR(64)
- `instrument_key`: VARCHAR(120)
- `strategy_id`: VARCHAR(64)
- `quantity`: INT
- `entry_price`: DOUBLE PRECISION
- `entry_time`: INT
- `entry_cost`: DOUBLE PRECISION
- `current_price`: DOUBLE PRECISION
- `stop_loss`: DOUBLE PRECISION
- `target_price`: DOUBLE PRECISION
- `highest_price`: DOUBLE PRECISION
- `status`: VARCHAR(32) (`OPEN`, `CLOSED`)
- `unrealized_pnl`: DOUBLE PRECISION
- `created_at`: TIMESTAMP WITH TIME ZONE

