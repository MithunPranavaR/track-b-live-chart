# Market Lab: Equity Swing Trading User Guide

## Overview

The **Equity Swing Trading Module** in Market Lab provides institutional-grade swing trading capabilities for Indian cash equities (NSE). Designed for multi-day holding periods (2 to 30 trading sessions), the module runs alongside the existing intraday indexing system without any interference with intraday ORB strategies.

---

## 1. Navigating to Swing Trading

In Market Lab's top navigation bar, click on **Swing Trading** (briefcase icon). The workspace consists of 5 specialized sub-views:

1. **Dashboard & Overview**: High-level portfolio KPIs, NIFTY 50 macro market regime, open paper positions summary, and top qualified swing setups.
2. **Opportunity Scanner**: End-of-Day (EOD) and intraday screening engine across 2,754+ NSE cash equities with institutional composite scoring (0–100) and explicit rejection auditing.
3. **Stock Chart & Technical Deep Dive**: Dedicated Lightweight Charts interactive canvas supporting Daily (1D), Weekly (1W), and Monthly (1M) timeframes, dynamic EMA 20/50, SMA 200, Donchian Channels, Volume, and RSI(14).
4. **Portfolio Backtester**: Multi-day cash-equity portfolio backtester with realistic T+1 Open execution, slippage modeling, and itemized Indian delivery statutory costs (STT, DP charges, GST, Stamp Duty).
5. **Paper Portfolio**: Simulated zero-broker portfolio with real-time mark-to-market accounting, trailing stop adjustments, order logs, and trade journaling.

---

## 2. Using the Opportunity Scanner

1. **Select Universe**: Choose from `NIFTY 50 Benchmark`, `NIFTY 100 Leaders`, `All NSE Cash Equities`, or custom user watchlists.
2. **Set Min Institutional Score**: Adjust the threshold slider (default: `60/100`). The scoring engine evaluates 7 pillars:
   - Trend Strength (20 pts)
   - Relative Strength vs NIFTY 50 (20 pts)
   - Base & Volatility Contraction (20 pts)
   - Breakout & Volume Expansion (15 pts)
   - Market Regime Alignment (10 pts)
   - Liquidity & Tradeability (10 pts)
   - Risk-Reward Efficiency (5 pts)
3. **Filter Strategies**: Toggle specific setup families (Breakout, Pullback, Donchian, RS Momentum, Mean Reversion).
4. **Click "Run EOD Opportunity Scan"**:
   - **Qualified Tab**: Shows actionable candidates sorted by score with recommended entry, stop-loss, target, and planned R:R.
   - **Rejections Tab**: Provides complete quantitative transparency on why stocks were disqualified (e.g. *Below 200 SMA*, *Inside 20-day range*, *Turnover below threshold*).

---

## 3. Placing Simulated Paper Trades

1. In either the **Opportunity Scanner** or **Stock Chart**, click **"Trade" / "Paper Trade"**.
2. The **Simulated Cash Delivery Order Modal** appears:
   - Displays estimated entry price, suggested stop loss, and target price.
   - Computes integer share quantity based on available portfolio cash and risk budget.
   - Shows live preview of required capital and statutory Indian delivery costs.
3. Click **"Execute Paper Buy Order"**:
   - Order fills immediately in virtual cash ledger.
   - Tracks unrealized P&L mark-to-market.
   - Dynamic trailing stop update enabled with a single click.

