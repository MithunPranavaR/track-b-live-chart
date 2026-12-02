# Market Lab — Options Lab User Guide & Workstation Manual

## 1. Overview
The **Options Lab** is an institutional-grade research and backtesting workstation engineered specifically for Indian National Stock Exchange (NSE) equity derivative options (`NIFTY 50`, `BANKNIFTY`, `FINNIFTY`, `MIDCPNIFTY`).

Unlike conventional index backtesters that multiply index points by a fixed multiplier, Options Lab executes trades against **actual historical option contract premium candles** (Long Call `BUY CE` / Long Put `BUY PE`) with dynamic strike selection, relative expiry rules, changing lot sizes, and date-effective statutory tax calculation.

---

## 2. Navigating the Workstation Tabs

The workstation is divided into 7 primary workspaces accessible from the top tab bar:

| Tab | Purpose & Features |
| :--- | :--- |
| **Overview** | System status, Upstox API connectivity, entitlement verification, and quick-start workflow. |
| **Backtest Studio** | Dual synchronized candlestick charts (Underlying Spot + Option Premium), interactive parameter drawer, contract inspector, and trade ledger. |
| **Option Chain Explorer** | Live and point-in-time option chain matrix with Greeks (IV, Delta, Gamma, Theta, Vega), open interest (OI), and bid/ask depth. |
| **Contract Explorer** | Point-in-time search across active and historical expired option contracts with strike, expiry, lot size, and tick size details. |
| **Data Lab** | Diagnostic cache manager, Upstox API quota tracker, and historical contract resolution status. |
| **Saved Runs** | Persistent repository of historical options backtests with execution snapshots, P&L equity curves, and performance metrics. |
| **Strategy Comparison** | Side-by-side analytical benchmarking across multiple strategies, moneyness profiles, and execution regimes. |

---

## 3. Configuring an Options Backtest

### 3.1. Underlying & Strategy Selection
- **Underlying**: Select index symbol (e.g. `NIFTY 50`, `BANKNIFTY`). The workstation automatically updates the prevailing lot size (`65` for NIFTY) and strike step (`50` points).
- **Strategy**: Choose any directional strategy from the library, including the standard and 13 inverse ORB strategies (`EmaPullbackStrategy`, `InverseOrbVersion1Strategy`, `IndiaOrbPdhPdlStrategy`, etc.).
- **Timeframes**: Configure independent timeframes for the **Underlying Signal Engine** (e.g. `15m` candles) and the **Option Premium Execution Engine** (e.g. `5m` or `1m` candles).

### 3.2. Expiry & Roll Rules
- **Nearest Weekly Expiry**: Selects the weekly contract expiring on or immediately after the signal date (`min_dte <= DTE <= max_dte`).
- **Next Weekly Expiry**: Rolls to the subsequent weekly cycle to mitigate extreme expiration-day gamma risk and theta decay.
- **Current Monthly Expiry**: Selects the monthly contract (last Thursday of the month).
- **Fixed Expiry Date**: Pins all trades to a specific target expiry date for focused expiration cycle studies.

### 3.3. Strike & CE/PE Mapping
- **Moneyness / Strike Rule**:
  - `ATM`: Closest strike to the underlying spot price at signal bar close.
  - `ITM_1` / `ITM_2`: 1 or 2 strikes in-the-money (higher delta $\approx 0.60 - 0.75$, lower theta drag).
  - `OTM_1` / `OTM_2`: 1 or 2 strikes out-of-the-money (lower delta $\approx 0.25 - 0.40$, higher leverage, higher theta decay).
  - `STRIKE_OFFSET`: Exact relative strike offset in points (e.g. `+100` or `-150`).
- **Signal-to-Leg Mapping**:
  - `LONG -> BUY CE | SHORT -> BUY PE` (Standard directional buying).
  - `LONG -> BUY PE | SHORT -> BUY CE` (Inverse hedging).
  - `CALLS_ONLY` / `PUTS_ONLY` (Regime-specific filtering).

### 3.4. Capital & Lot Sizing
- **Position Sizing Mode**:
  - `Fixed Lots`: Constant number of lots per trade (e.g. `1 Lot = 65 shares`).
  - `Capital Allocation`: Allocates a fixed capital budget (e.g. ₹50,000) per trade, sizing quantity to floor multiple of lot size.
  - `Risk Percentage`: Sizes position based on premium stop-loss distance relative to portfolio capital.
- **Exchange Constraints**: Automatically enforces historical lot size changes and the NSE freeze quantity limit (`1,755` shares for NIFTY).

### 3.5. Option Premium Exit Rules
- **Stop-Loss %**: Maximum adverse premium excursion (e.g. `25%` stop-loss).
- **Target %**: Profit taking target on option premium (e.g. `45%` gain).
- **Trailing Stop %**: Dynamically trails the peak favorable premium reached during the trade.
- **Max Loss Cap (₹)**: Hard monetary limit (e.g. `₹5,000` max risk per trade).
- **Underlying Spot Invalidation**: Automatically closes the option position if the underlying index violates its technical structural stop, preserving option capital regardless of premium indicators.
- **Intraday Square-off**: Closes open positions at `15:15 IST` to eliminate overnight gap risk.

---

## 4. Analyzing Backtest Results

### 4.1. Synchronized Dual Candlestick Charts
When inspecting any trade in the ledger:
1. **Top Chart**: Displays the underlying spot index candles with entry and exit markers.
2. **Bottom Chart**: Displays the real historical option premium candles with horizontal dashed lines marking:
   - Blue: `ENTRY` fill price (adjusted for adverse slippage).
   - Green: `TARGET` price.
   - Red: `STOP LOSS` price.

### 4.2. Contract & Fill Inspector
Displays complete quantitative provenance for the selected trade:
- **Contract Identifier**: Upstox instrument key (e.g. `NSE_FO|45240`), strike, expiry, DTE, and traded lot size.
- **Excursion Metrics**: Maximum Favorable Excursion (MFE) and Maximum Adverse Excursion (MAE) in premium points.
- **Option Greeks Snapshot**: Point-in-time Implied Volatility (IV), Delta ($\Delta$), Gamma ($\Gamma$), Theta ($\Theta$), and Vega ($\mathcal{V}$).
- **Statutory Cost Breakdown**: Itemized audit of Brokerage, Sell STT, NSE Exchange Turnover charges, IPFT, SEBI fees, Stamp Duty, and GST.
