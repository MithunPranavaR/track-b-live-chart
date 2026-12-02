# Market Lab — Options Lab Backtesting Methodology

## 1. Core Backtesting Paradigm

Options Lab resolves the fundamental limitation of standard index backtesting: **simulating synthetic index points instead of non-linear option contracts**.

```
Standard Backtester:    Index Signal -> Simulated Index Point PnL -> Point Value Multiplier
Options Lab:            Index Signal -> Resolve Point-in-Time Contract -> Fetch Premium Candles -> Simulate Option Execution
```

---

## 2. Execution Pipeline & Event Loop

1. **Signal Generation (Bar $T$)**:
   - The underlying signal strategy runs on index candles at the signal timeframe (e.g. 15m).
   - Signals are generated strictly on candle CLOSE at timestamp $T$.
2. **Contract Resolution (Timestamp $T$)**:
   - The contract resolver matches the underlying index spot close to available contracts expiring on or after the trade date.
   - Strike is determined using the configured moneyness rule (ATM, ITM, OTM).
   - Lot size is resolved dynamically based on historical exchange regulations (e.g. 50 pre-April 2024, 25 May-Oct 2024, 65 currently).
3. **Execution on First Option Candle ($T+1$)**:
   - Execution occurs at the **OPEN** of the next option candle.
   - Lookahead bias is strictly prevented: entry price is never assumed to be the close of bar $T$.
   - **Adverse Slippage** is added to entry price and subtracted from exit price:
     $$\text{Fill Price}_{\text{Buy}} = \text{RoundToTick}(\text{Open} + \text{Slippage})$$
     $$\text{Fill Price}_{\text{Sell}} = \text{RoundToTick}(\text{Open} - \text{Slippage})$$
     Tick size is enforced at `₹0.05`.
4. **Intra-Trade Invalidation & Exit Triggers**:
   During holding bars, the engine monitors every option bar:
   - **Stop-Loss Hit**: If $\text{Low} \le \text{Stop Premium}$.
   - **Target Hit**: If $\text{High} \ge \text{Target Premium}$.
   - **Trailing Stop Hit**: If trailing threshold is breached from peak MFE.
   - **Underlying Invalidation**: If the underlying index violates its technical signal stop, the trade is exited at the current option open/close.
   - **Max Holding Period / Intraday Square-off**: Exit at 15:15 IST.
5. **Gross & Net P&L Calculation**:
   $$\text{Gross P&L} = (\text{Exit Premium} - \text{Entry Premium}) \times \text{Quantity}$$
   $$\text{Net P&L} = \text{Gross P&L} - \text{Total Statutory Costs}$$
   $$\text{Total Costs} = \text{Brokerage} + \text{STT} + \text{Exchange Charges} + \text{IPFT} + \text{GST} + \text{SEBI} + \text{Stamp Duty}$$

---

## 3. Comparison of Market Lab Execution Models

| Feature | Synthetic Index | NIFTY Futures | Options Lab (Option Premium) |
| :--- | :--- | :--- | :--- |
| **Asset Class** | Cash Index (Simulated) | Index Futures | Index Options (Call / Put) |
| **PnL Formula** | $\Delta\text{Points} \times \text{PointValue} \times \text{Qty}$ | $\Delta\text{Points} \times \text{Qty}$ | $(\text{ExitPrem} - \text{EntryPrem}) \times \text{Qty}$ |
| **Linearity** | 1:1 Linear | 1:1 Linear | Non-linear ($\Delta, \Gamma, \Theta, \mathcal{V}$) |
| **Turnover Basis** | N/A (Points only) | Full Notional Contract Value ($\approx ₹12\text{L} - ₹30\text{L}$) | Option Premium Turnover ($\approx ₹15\text{K} - ₹50\text{K}$) |
| **STT Calculation** | None (₹0.00) | $0.02\%$ on Futures Sell Turnover ($\approx ₹240 - ₹300$) | Date-effective $\%$ on Option Sell Premium ($\approx ₹20 - ₹50$) |
| **Time Decay (Theta)** | None | None | Real daily/intraday theta erosion |
| **Holding Capital** | User-defined margin | Full exchange margin ($\approx ₹1.2\text{L} - ₹1.8\text{L}$) | Option Premium only ($\text{Premium} \times \text{Qty}$) |
