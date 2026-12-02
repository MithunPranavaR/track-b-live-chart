# Market Lab — Indian Options Statutory Cost & Tax Model

## 1. Overview
The Options Lab cost model enforces authentic Indian market regulations set by the Securities and Exchange Board of India (SEBI), National Stock Exchange of India (NSE), and Department of Revenue.

Unlike futures or equity trading where turnover is computed from underlying spot or futures price, **options turnover for statutory taxes is calculated strictly on the OPTION PREMIUM TURNOVER**:
$$\text{Buy Option Turnover} = \text{Entry Premium} \times \text{Quantity}$$
$$\text{Sell Option Turnover} = \text{Exit Premium} \times \text{Quantity}$$
$$\text{Total Option Turnover} = \text{Buy Option Turnover} + \text{Sell Option Turnover}$$

---

## 2. Date-Effective Statutory Tax Schedule

Options Lab incorporates the historical regulatory schedule for options trading on NSE:

| Effective Period | STT on Sell Premium | NSE Exchange Turnover | Stamp Duty (Buy Only) | SEBI Turnover Charges | GST |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Pre-April 2023** | $0.05\%$ | $0.0500\%$ | $0.003\%$ | ₹10 / crore ($0.0001\%$) | $18\%$ on (Brokerage + Exchange) |
| **Apr 2023 – Sep 2024** | $0.0625\%$ | $0.0505\%$ | $0.003\%$ | ₹10 / crore ($0.0001\%$) | $18\%$ on (Brokerage + Exchange) |
| **Oct 2024 – Mar 2026** | $0.10\%$ (Budget 2024 hike) | $0.0350\%$ (True-to-label) | $0.003\%$ | ₹10 / crore ($0.0001\%$) | $18\%$ on (Brokerage + Exchange) |
| **April 2026 onwards** | $0.10\%$ | $0.0350\%$ | $0.003\%$ | ₹10 / crore ($0.0001\%$) | $18\%$ on (Brokerage + Exchange) |

---

## 3. Detailed Itemized Formulas

1. **Brokerage**:
   $$\text{Brokerage} = \text{Brokerage per Order} \times 2 = ₹20 \times 2 = ₹40.00$$
2. **Securities Transaction Tax (STT)**:
   $$\text{STT} = \text{Round}(\text{Sell Option Turnover} \times \text{STT Rate}, 2)$$
   *(Note: Levied strictly on sell leg for non-exercised options)*
3. **NSE Exchange Turnover Charges**:
   $$\text{Exchange Charges} = \text{Round}(\text{Total Option Turnover} \times \text{NSE Rate}, 2)$$
4. **Investor Protection Fund Trust (IPFT)**:
   $$\text{IPFT} = \text{Round}(\text{Total Option Turnover} \times 0.000001, 2)$$
5. **SEBI Regulatory Charges**:
   $$\text{SEBI Fee} = \text{Round}(\text{Total Option Turnover} \times 0.000001, 2)$$
6. **Stamp Duty**:
   $$\text{Stamp Duty} = \text{Round}(\text{Buy Option Turnover} \times 0.00003, 2)$$
   *(Note: Levied strictly on buyer / entry leg)*
7. **Goods & Services Tax (GST)**:
   $$\text{GST} = \text{Round}((\text{Brokerage} + \text{Exchange Charges}) \times 18\%, 2)$$
8. **Total Statutory Costs**:
   $$\text{Total Costs} = \text{Brokerage} + \text{STT} + \text{Exchange Charges} + \text{IPFT} + \text{SEBI Fee} + \text{Stamp Duty} + \text{GST}$$

---

## 4. Contrast: Futures Cost vs Options Cost

Take a sample trade of 1 Lot of NIFTY 50 (`Quantity = 65`):
- Spot / Futures Entry: `₹24,000` | Spot / Futures Exit: `₹24,050` (50 points gain)
- Option Entry Premium: `₹200` | Option Exit Premium: `₹230` (30 points gain)

| Cost Component | NIFTY Futures | NIFTY Options |
| :--- | :--- | :--- |
| **Turnover Base** | Spot $\times$ Qty ($\approx ₹15,60,000$) | Premium $\times$ Qty ($\approx ₹13,000$) |
| **STT** | ₹312.65 (on ₹15.63L sell turnover) | ₹14.95 (on ₹14.95K sell turnover) |
| **Exchange Charges** | ₹54.12 | ₹9.78 |
| **Stamp Duty** | ₹31.20 | ₹0.39 |
| **Brokerage (Roundtrip)** | ₹40.00 | ₹40.00 |
| **GST (18%)** | ₹16.94 | ₹8.96 |
| **Total Costs** | **₹455.51** | **₹74.15** |
| **Cost as % of Gross P&L** | $\approx 14.0\%$ | $\approx 3.8\%$ |
