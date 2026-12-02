# Market Lab: Swing Portfolio Backtesting Methodology

## 1. Zero-Lookahead Causality & Bar Execution

In cash equity swing trading, premature execution is one of the most common backtest biases:
- **Bar Evaluation (Day T)**: Strategies evaluate indicators strictly computed on completed historical bars up to and including Day T close ($15:30$ IST). No future candle data is accessible.
- **Order Execution (Day T+1 Open)**: Qualified signals generated at Day T close are executed on **Day T+1 Open** with realistic buy-side slippage ($0.05\%$).
- **Intraday Stops & Targets**: During session T+1, if price touches stop loss or target, the order is filled at the respective level with slippage.
- **Conservative Collision Handling**: If a session's high touches or exceeds the target price AND its low touches or falls below the stop loss, the simulation conservatively assumes the **stop loss was hit first**.

---

## 2. Integer-Share Sizing & Cash Flow Accounting

Unlike single-asset futures backtests, a multi-asset equity swing backtest enforces strict multi-asset portfolio accounting:
1. **Integer Quantities**: All share purchases are floored to whole integer units:
   $$\text{qty} = \lfloor \text{risk\_budget} / \text{risk\_per\_share} \rfloor$$
2. **Hard Cash Constraints**: The simulator verifies available cash balance:
   $$\text{qty} \times \text{price} + \text{buy\_delivery\_costs} \le \text{Available Cash}$$
   If cash is insufficient, the position size is scaled down or rejected.
3. **Single-Stock Allocation Cap**: Position outlay is capped at $15\%$ of total portfolio equity.
4. **Max Concurrent Positions**: A hard ceiling of $8$ concurrent open positions is enforced.

---

## 3. Indian Statutory Delivery Cost Model

Every simulated trade accurately deducts itemized regulatory and brokerage charges per NSE cash delivery guidelines:

1. **Brokerage**: $\min(₹20, 0.05\% \text{ of turnover})$ per order leg.
2. **Securities Transaction Tax (STT)**: $0.10\%$ on Buy turnover + $0.10\%$ on Sell turnover.
3. **Stamp Duty**: $0.015\%$ on Buy turnover only.
4. **Exchange Turnover Charges**: $0.00325\%$ of total turnover.
5. **SEBI Turnover Fee**: $0.0001\%$ of total turnover.
6. **Goods & Services Tax (GST)**: $18\%$ on $(\text{Brokerage} + \text{Exchange Charges} + \text{SEBI Fee})$.
7. **Depository Participant (DP) Charges**: Flat $₹15.93$ (₹13.50 + 18% GST) per sell delivery execution.
8. **Slippage**: $0.05\%$ execution friction on both entry and exit.

---

## 4. Mark-to-Market Portfolio Equity Curve

At the close of each calendar trading session $T$:
$$\text{Portfolio Equity}_T = \text{Cash}_T + \sum_{i \in \text{Open}} (\text{Shares}_i \times \text{Close}_{i, T})$$

The simulation records daily equity, available cash, active exposure, and drawdown percentages, computing annualized Sharpe and Sortino ratios based on authentic 252-day Indian equity market sessions.

