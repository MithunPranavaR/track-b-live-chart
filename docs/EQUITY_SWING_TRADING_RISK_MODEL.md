# Market Lab: Swing Trading Portfolio Risk & Position Sizing Model
## Institutional Risk Governance for Indian Cash Equities (NSE)

### 1. Risk Principles for Cash Equities

Unlike leveraged index futures with standardized exchange lot sizes and mandatory intraday square-offs, cash equity swing trading entails multi-day holding periods, overnight gap risk, corporate actions, and liquidity variance across different market capitalization tiers.

The **Market Lab Swing Risk Engine** enforces conservative institutional principles:
- **Strict Risk Budgeting**: No trade risks more than $0.50\%$ of current total portfolio equity.
- **Concentration Limits**: No single stock may exceed $15.0\%$ of total portfolio equity.
- **Sector Exposure Limits**: No single sector may exceed $30.0\%$ of total portfolio equity. Unclassified instruments are pooled into an explicit `UNCLASSIFIED` sector bucket subjected to the same 30% ceiling, preventing unclassified stocks from silently dominating the portfolio.
- **Aggregate Open Risk Cap**: Total sum of open portfolio risk ($\sum \text{risk\_per\_share} \times \text{shares}$) is capped at $3.0\%$ of portfolio equity.
- **Liquidity Participation Cap**: Total position shares cannot exceed $1.0\%$ of the stock's 20-day Average Daily Volume (ADV), ensuring market impact remains negligible upon execution.
- **Cash Reservation for Pending Orders**: Unexecuted limit/open orders reserve capital against available cash, preventing cash over-allocation across simultaneous orders.

---

### 2. Structural Stop Integrity (Zero Synthetic Clamping)

> [!CAUTION]
> **No Synthetic Stop Clamping**: The risk engine strictly preserves technical and structural stops identified by strategy rules (e.g. support pivots, Donchian lows, ATR buffers). If a structural stop exceeds $8.0\%$ from the entry price, the trade is **rejected outright** with rejection code `EXCESSIVE_STOP_DISTANCE`. The system never artificially tightens the stop to fit the $0.5\%$ budget, as synthetic stop clamping creates artificial stop-outs and distorts position sizing.

---

### 3. Mathematical Position Sizing Algorithm

For an entry signal at price $P_{\text{entry}}$ with a structural stop loss at $P_{\text{stop}}$ on a portfolio with total equity $E$, available unreserved cash $C$, and current sector allocation $A_{\text{sector}}$:

#### Step 1: Structural Stop Distance Verification
$$R_{\text{share}} = P_{\text{entry}} - P_{\text{stop}}$$
$$\text{Distance}_{\text{pct}} = \frac{R_{\text{share}}}{P_{\text{entry}}}$$

If $R_{\text{share}} \le 0 \implies \text{Reject (`INVALID_STOP_PRICE`)}$  
If $\text{Distance}_{\text{pct}} > 0.08 \implies \text{Reject (`EXCESSIVE_STOP_DISTANCE`)}$

#### Step 2: Risk-Budgeted Quantity
$$\text{Budget}_{\text{risk}} = E \times \text{risk\_per\_trade\_pct} \quad (0.005 \times ₹10,00,000 = ₹5,000)$$
$$Q_{\text{risk}} = \left\lfloor \frac{\text{Budget}_{\text{risk}}}{R_{\text{share}}} \right\rfloor$$

#### Step 3: Available Cash & Capital Sizing Constraints
$$Q_{\text{cash}} = \left\lfloor \frac{C_{\text{unreserved}}}{P_{\text{entry}}} \right\rfloor$$
$$Q_{\text{stock\_cap}} = \left\lfloor \frac{E \times 0.15}{P_{\text{entry}}} \right\rfloor$$
$$Q_{\text{sector\_cap}} = \left\lfloor \frac{(E \times 0.30) - A_{\text{sector}}}{P_{\text{entry}}} \right\rfloor$$
$$Q_{\text{liquidity\_adv}} = \left\lfloor \text{ADV}_{20} \times 0.01 \right\rfloor$$

#### Step 4: Constrained Integer Share Sizing
$$Q_{\text{final}} = \min(Q_{\text{risk}}, Q_{\text{cash}}, Q_{\text{stock\_cap}}, Q_{\text{sector\_cap}}, Q_{\text{liquidity\_adv}})$$

#### Step 5: Capacity & Concentration Approval
If $Q_{\text{final}} \le 0$:
- Reject with exact binding constraint: `INSUFFICIENT_CASH`, `SECTOR_CAP_EXCEEDED`, or `ADV_LIQUIDITY_RESTRICTION`.
If open active positions $\ge 8$:
- Reject with `MAX_POSITIONS_REACHED`.
If aggregate open risk $+ (Q_{\text{final}} \times R_{\text{share}}) > (E \times 0.03)$:
- Reject with `AGGREGATE_RISK_LIMIT_EXCEEDED`.

---

### 4. Separation of Initial Risk vs Adverse Gap Risk

The risk engine explicitly differentiates:
1. **Initial Risk (`initial_risk_inr`)**:
   $$\text{Initial Risk} = Q_{\text{final}} \times (P_{\text{entry}} - P_{\text{stop}})$$
   Bounded strictly by the $0.50\%$ risk budget under orderly market execution.
2. **Adverse Gap Risk (`gap_adverse_risk_inr`)**:
   $$\text{Adverse Gap Risk} = Q_{\text{final}} \times (P_{\text{entry}} - \text{GapOpen}_{\text{simulated}})$$
   Quantifies tail-risk exposure when overnight gaps bypass structural stops before market opening fills can take place.

---

### 5. Dynamic Stop Loss & Trailing Management

- **Break-Even Stop**: Position trailing shifts stop loss to $P_{\text{entry}}$ upon achieving $+1.0R$ favorable excursion.
- **Moving Average Trailing**: In momentum breakout runners, trailing stops follow `EMA20 - 0.25 * ATR(14)`.
- **One-Way Ratchet Invariant**: Stops can only move in the favorable direction (increasing for long positions); downward adjustments are strictly prohibited by the position manager.
