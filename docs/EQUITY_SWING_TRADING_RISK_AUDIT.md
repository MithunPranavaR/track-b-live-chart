# Equity Swing Trading — Risk Engine & Capital Protection Audit
**Project**: Market Lab | Cash-Equity Swing Module  
**Date**: November 9, 2026  

---

## 1. Multi-Tier Risk Architecture

The [`SwingRiskEngine`](file:///d:/Repository/track-b-live-chart/backend/app/services/swing/risk_engine.py) implements institutional portfolio safeguards designed specifically for Indian cash equities:

```mermaid
flowchart TD
    Setup["New Candidate Signal"] --> StopCheck{"Structural Stop <= 8.0%?"}
    StopCheck -- No --> RejectStop["REJECT: Structural Validity Compromised"]
    StopCheck -- Yes --> PosSizing["Calculate Quantity Constraints"]
    PosSizing --> C1["1. Risk Budget: 0.5% - 1.0% Portfolio"]
    PosSizing --> C2["2. Unreserved Cash Availability"]
    PosSizing --> C3["3. Single-Stock Cap: 15% Max"]
    PosSizing --> C4["4. Sector Cap: 30% Max"]
    PosSizing --> C5["5. ADV Participation: 1% Max"]
    C1 & C2 & C3 & C4 & C5 --> MinQty["Take Minimum Integer Shares"]
    MinQty --> FinalCheck{"Shares >= 1 & Slots Available?"}
    FinalCheck -- No --> RejectCap["REJECT: Capital / Position Limits"]
    FinalCheck -- Yes --> Approve["APPROVE: Order Sized & Cash Reserved"]
```

---

## 2. Structural Stop Loss Integrity

### Invariant: Never Silently Alter Structural Stops
In systematic swing trading, the stop-loss price represents the technical invalidation level of the pattern (e.g., $C_2$ pivot low in VCP, swing low in pullback, 10-day low in RS).
- **Flawed approach**: Tightening the stop artificially to force an oversized position into the risk budget.
- **Hardened Market Lab rule**: If `(entry_price - stop_price) / entry_price > max_stop_distance_pct` ($8.0\%$), the trade is **rejected**. The technical invalidation level is never tampered with.

---

## 3. Position Sizing Formula

$$\text{Final Quantity} = \min \left( Q_{\text{risk}}, Q_{\text{cash}}, Q_{\text{stock}}, Q_{\text{sector}}, Q_{\text{adv}} \right)$$

Where:
- $Q_{\text{risk}} = \lfloor \frac{\text{Risk Budget}}{\text{Entry} - \text{Stop}} \rfloor$
- $Q_{\text{cash}} = \lfloor \frac{\text{Available Cash} - \text{Est. Fees}}{\text{Entry} \times (1 + \text{Est. Cost Rate})} \rfloor$
- $Q_{\text{stock}} = \lfloor \frac{\text{Portfolio Equity} \times 0.15}{\text{Entry}} \rfloor$
- $Q_{\text{sector}} = \lfloor \frac{\max(0, \text{Portfolio Equity} \times 0.30 - \text{Current Sector Capital})}{\text{Entry}} \rfloor$
- $Q_{\text{adv}} = \lfloor \text{20-day Volume SMA} \times 0.01 \rfloor$

---

## 4. Gap Risk & Disclosures

### Overnight Opening Gap Reality
Indian cash equities frequently experience opening gaps due to global market developments, corporate earnings, or macroeconomic announcements.
- **Entry Gap Protection**: If a stock gaps up $> 2.5\%$ above Day T close, the pending order is cancelled to prevent chasing extended risk.
- **Stop Gap Realism**: If a stock gaps down below the stop price at the open, execution occurs at the **Open**, accepting the gap loss rather than assuming an unrealistic fill at the theoretical stop.

