# Market Lab: Authoritative Indian Cash Equity Transaction Cost Model

## Overview

Transaction costs and friction in Indian cash equities differ substantially from leveraged derivative index trading. The Market Lab Swing Trading Module implements a multi-broker, effective-dated regulatory and brokerage cost framework reflecting published fee schedules from **Upstox**, **Zerodha**, and **NSE Circulars**.

---

## 1. Broker Profiles

| Cost Component | Upstox Equity Delivery | Zerodha Equity Delivery | Statutory / Regulatory Basis |
|---|---|---|---|
| **Brokerage** | **₹20 flat** per executed order | **₹0 (Zero)** | Broker tariff schedule |
| **DP Charges (Sell Only)** | **₹20 per scrip per day** (+ 18% GST = ₹23.60) | **₹13.50 per scrip per day** (+ 18% GST = ₹15.93) | Depository Participant (CDSL/NSDL) |
| **STT (Securities Transaction Tax)** | **0.10%** on Buy + **0.10%** on Sell turnover | **0.10%** on Buy + **0.10%** on Sell turnover | Ministry of Finance, Govt of India |
| **Stamp Duty** | **0.015%** on Buy turnover only | **0.015%** on Buy turnover only | Indian Stamp Act (Buy side only) |
| **SEBI Turnover Fee** | **₹10 per crore** (0.0001% of turnover) | **₹10 per crore** (0.0001% of turnover) | Securities & Exchange Board of India |
| **IPFT (Investor Protection Fund)** | **₹10 per crore** (0.0001% of turnover) | **₹10 per crore** (0.0001% of turnover) | NSE Investor Protection Trust |
| **GST (Goods & Services Tax)** | **18%** on (Brokerage + Exchange + SEBI + IPFT + DP) | **18%** on (Exchange + SEBI + IPFT + DP) | Govt of India GST Schedule |
| **Execution Slippage** | Configurable (Default **0.05%** per leg) | Configurable (Default **0.05%** per leg) | Model friction on entry & exit |

---

## 2. Effective-Dated NSE Transaction Fee Schedule

The National Stock Exchange of India (NSE) has revised its transaction charges multiple times between 2022 and 2026. The Market Lab cost engine dynamically determines the exact applicable rate based on the historical execution date of each simulated trade:

| Historical Effective Period | NSE Equity Cash Fee Rate | Circular / Source Reference |
|---|---|---|
| **Prior to 01-Apr-2024** | **0.00345%** (₹3.45 per lakh) | Standard historical NSE fee schedule |
| **01-Apr-2024 to 30-Sep-2024** | **0.00322%** (₹3.22 per lakh) | Rollback of 6% turnover discount |
| **01-Oct-2024 to 28-Feb-2026** | **0.00297%** (₹2.97 per lakh) | SEBI true-to-label single turnover fee revision |
| **01-Mar-2026 onwards** | **0.00307%** (₹3.07 per lakh) | NSE Circular NSE/F&A/66731 / Upstox revised schedule |

---

## 3. Order Leg Itemization

Every order execution records itemized breakdown:
- `turnover = price * quantity`
- `brokerage = broker_profile.brokerage_per_order`
- `stt = turnover * 0.001` (both Buy & Sell)
- `stamp_duty = turnover * 0.00015` (Buy only)
- `exchange_charges = turnover * effective_rate_nse(date)`
- `ipft = turnover * 0.000001`
- `sebi = turnover * 0.000001`
- `dp_charges = broker_profile.dp_charge` (Sell only)
- `gst = 18% * (brokerage + exchange + sebi + ipft + dp)`
- `slippage = turnover * slippage_pct`
- `total_cost = sum(all_components)`

