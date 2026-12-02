# Market Lab — Options Lab Execution & Date-Effective Cost Model

## 1. Option-Premium Execution Rules (`backend/app/services/options/backtester.py`)

### 1.1 Zero Look-Ahead & Next-Bar Open Entry
- Underlying index strategy signals (`LONG` / `SHORT`) are evaluated at the close of underlying bar `T`.
- Contract selection (`select_option_contract_at_signal`) uses only `signal_date` and `signal_spot_price` at `T`.
- Order fill occurs at the **open of the first eligible option contract candle strictly after `T`**, adjusted for adverse slippage (`NEXT_BAR_OPEN_WITH_SLIPPAGE`, `FIXED_TICK_SLIPPAGE`, `FIXED_PERCENT_SLIPPAGE`, or `CONSERVATIVE_SPREAD_PROXY`) and rounded to the contract's `tick_size` (`₹0.05`).

### 1.2 Lot Size, Freeze Quantity & Capital Sufficiency
- Every option position is sized in whole lots (`quantity = lots * lot_size`, e.g., `65` units/lot for NIFTY 50).
- Single-order quantity is capped at the NSE exchange freeze limit (`freeze_quantity = 1755` -> max `27` lots).
- If available capital cannot fund at least `1 lot` (`entry_premium * lot_size + estimated_charges`), the signal is rejected with `INSUFFICIENT_CAPITAL_FOR_ONE_LOT`.

### 1.3 Intrabar Collision & Gap Handling
- If an option bar's `low <= active_stop` and `high >= target_premium` on the same candle, `ambiguous_intrabar_collisions` is incremented and `conservative_stop_first` resolves the trade as a stop-loss first.
- If a subsequent option bar opens below `active_stop` (adverse opening gap), the exit fills at the gap open (`min(c_open, active_stop)`) plus adverse sell slippage.

---

## 2. Date-Effective Indian NSE Options Statutory Cost Schedule (`backend/app/services/options/cost_model.py`)

All percentage rates apply strictly to **Option Premium Turnover (`premium * quantity`)**:

| Historical Epoch | STT (Sell Option Premium Only) | NSE Exchange Turnover | NSE IPFT | SEBI Turnover | Stamp Duty (Buy Premium) | Brokerage | GST |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Pre-Apr 2023** | `0.05%` | `0.053%` | `0.0005%` | `0.0001%` | `0.003%` | `₹20/order` | `18%` on (Brok + Exch + SEBI + IPFT) |
| **Apr 2023 – Sep 2024** (Finance Act 2023) | `0.0625%` | `0.0495%` | `0.0005%` | `0.0001%` | `0.003%` | `₹20/order` | `18%` |
| **Oct 2024 – Mar 2026** (Finance Act 2024 & True-to-Label) | `0.10%` | `0.03503%` | `0.0005%` | `0.0001%` | `0.003%` | `₹20/order` | `18%` |
| **Apr 2026 onward** | `0.15%` | `0.03503%` | `0.0005%` | `0.0001%` | `0.003%` | `₹20/order` | `18%` |
