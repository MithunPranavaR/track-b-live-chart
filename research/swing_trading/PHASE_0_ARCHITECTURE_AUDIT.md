# Phase 0 — Architecture Audit & Integration Plan
## Market Lab: Indian Equity Swing Trading Engine

**Date:** November 2026  
**Auditor:** Senior Quantitative Architect & Full-Stack Engineer  
**Status:** Approved for Implementation

---

## 1. Executive Summary

This document establishes the architectural foundation and integration plan for introducing a dedicated **Indian Equity Swing Trading Module** into Market Lab. 

The existing application provides institutional-grade intraday ORB backtesting, live indexing, and multi-timeframe analytics for NSE/BSE indices. The new swing trading module introduces multi-day, long-only, delivery-based cash equity trading across NSE equities (Nifty 50, Nifty 100, Nifty 200, Nifty 500, and user watchlists) operating on **Daily (1D)**, **Weekly (1W)**, and **Monthly (1M)** timeframes.

---

## 2. Invariant Rules & System Boundaries

1. **Intraday Preservation Guarantee**: The existing Market Charts, Live Chart, ORB strategy registry (`OrbBaselineStrategy`, `OrbVersion2Strategy`, `OrbVersion2_2Strategy`, `v2.3`, etc.), intraday backtester, and WebSocket feed must remain 100% untouched and functional.
2. **Zero Broker Execution Risk**: The swing engine is strictly paper-trading and research simulation. No live order placement, modification, cancellation, or GTT APIs will be added. Upstox access remains strictly read-only for market data.
3. **No Code Duplication**:
   - Upstox API V3 historical candle retrieval, connection pooling, and multi-window rate limiting in `app.providers.upstox.UpstoxClient` are reused directly.
   - The verified PostgreSQL candle cache (`chart_candles` and `candle_cache_ranges`) is reused directly for daily (`1d`) equity OHLCV.
   - Database connection management in `app.storage.database` is reused.
4. **Isolated Namespace**: All swing-specific models, services, and endpoints are isolated under `app.services.swing` and `/api/swing/*`, with dedicated database tables prefixed with `swing_`.

---

## 3. Reusable Infrastructure Analysis

| Component | Location | Reusability Assessment | Action |
|---|---|---|---|
| **Upstox Provider** | `backend/app/providers/upstox.py` | Full support for NSE BOD instrument master (2,754 NSE equities) and API V3 `fetch_date_range` for daily candles from 2000. | Reused without modification. |
| **Candle Cache (L1 + L2)** | `backend/app/services/market_data.py` & `chart_candles` | Stores any `(instrument_key, interval, candle_time)`. Verified range tracking in `candle_cache_ranges`. | Reused directly for `1d` daily bars. |
| **Database Engine** | `backend/app/storage/database.py` | SQLAlchemy SessionLocal, pooling, and reflection. | Add `swing_` tables via safe non-destructive migration. |
| **Market Calendar** | `backend/app/services/market_session.py` | NSE trading calendar (09:15 - 15:30 IST) and holiday tracking. | Reused and extended for weekly/monthly aggregation. |
| **Lightweight Charts** | `frontend/src/components/MarketChart.tsx` | High-performance canvas chart engine. | Reused and adapted for daily/weekly equity analysis with custom indicator overlays. |

---

## 4. Swing Module Component Architecture

```mermaid
flowchart TD
    subgraph Data Layer
        UP[Upstox API V3] --> UPM[NSE Equity Master & 1D Daily OHLCV]
        UPM --> MD[Market Data Service & L2 chart_candles]
        MD --> DS[Swing Data Service: 1D, 1W, 1M & Corporate Actions]
    end

    subgraph Intelligence & Strategy Engine
        DS --> IND[Swing Indicator Engine: EMA, SMA, ATR, RSI, ADX, Donchian, RS]
        IND --> REG[Market Regime Filter: NIFTY 50 Trend & Breadth]
        IND --> UNI[Universe & Liquidity Filter: NIFTY 50/100/200/500]
        UNI --> STRAT[Swing Strategy Registry]
        STRAT --> S1[VCP Breakout v1]
        STRAT --> S2[20/50 EMA Pullback v1]
        STRAT --> S3[Donchian Breakout v1]
        STRAT --> S4[Relative Strength Momentum v1]
        STRAT --> S5[RSI(2) Mean Reversion v1]
    end

    subgraph Scanner & Risk
        STRAT --> SCN[EOD Universe Scanner & Explainable Scoring 0-100]
        SCN --> NOTRADE{NO_TRADE Decision Gate}
        NOTRADE -->|Pass| SIG[Verified Trade Proposals]
        NOTRADE -->|Reject| REJ[Persisted Rejection Reasons]
        SIG --> RISK[Cash Position Sizing & Exposure Controls]
        RISK --> COST[Indian Delivery Cost Model: STT, Stamp, SEBI, GST, DP]
    end

    subgraph Simulation & Execution
        RISK --> BT[Dedicated Multi-Day Portfolio Backtester]
        RISK --> PP[Swing Paper Portfolio & Order State Machine]
    end

    subgraph API & UI
        BT --> API[/api/swing/* FastAPI Router]
        PP --> API
        SCN --> API
        API --> UI[React Swing Trading Workspace]
        UI --> D1[Swing Dashboard]
        UI --> D2[Stock Scanner]
        UI --> D3[Stock Detail & Chart]
        UI --> D4[Backtesting Cockpit]
        UI --> D5[Paper Portfolio & Journal]
    end
```

---

## 5. Indian Cash Delivery Transaction Cost Specification

Effective delivery cost structure for NSE cash equities:
- **Brokerage**: Configurable (Default: Flat ₹20 per executed order or 0.05%, whichever is lower).
- **STT (Securities Transaction Tax)**: 0.1% on buy turnover + 0.1% on sell turnover.
- **Stamp Duty**: 0.015% on buy turnover (payable by buyer).
- **Exchange Transaction Charges (NSE)**: 0.00325% on turnover.
- **SEBI Turnover Fee**: 0.0001% on turnover.
- **GST (Goods & Services Tax)**: 18% on (Brokerage + Exchange Charges + SEBI Charges).
- **DP (Depository Participant) Charges**: Flat ₹15.93 (₹13.50 CDSL/NSDL + 18% GST) per unique ISIN sold on delivery.
- **Slippage**: Configurable in percentage or points (Default: 0.05% on market entry fill).

---

## 6. Implementation Deliverables

1. **Documentation** (`docs/`):
   - `EQUITY_SWING_TRADING_ARCHITECTURE.md`
   - `EQUITY_SWING_TRADING_USER_GUIDE.md`
   - `EQUITY_SWING_TRADING_STRATEGIES.md`
   - `EQUITY_SWING_TRADING_DATA_MODEL.md`
   - `EQUITY_SWING_TRADING_BACKTEST_METHODOLOGY.md`
   - `EQUITY_SWING_TRADING_RISK_MODEL.md`
2. **Backend Services** (`backend/app/services/swing/`):
   - `universe.py`: Canonical NSE equity master, watchlists, predefined index universes, liquidity filters.
   - `data_service.py`: Daily, weekly, monthly OHLCV aggregation, corporate action handling.
   - `indicators.py`: Tested indicator calculations (EMA, SMA, RSI, ATR, ADX, Donchian, ROC, Relative Strength).
   - `cost_model.py`: Date-effective delivery cost model with itemized breakdown.
   - `risk_engine.py`: Long-only cash equity position sizing, stop-loss calculations, portfolio risk constraints.
   - `strategies.py`: 5 production swing strategies (VCP, EMA Pullback, Donchian, RS Momentum, RSI(2) Reversal).
   - `scanner.py`: Universe screening, candidate ranking (0-100 score), and NO_TRADE rejection engine.
   - `backtester.py`: Multi-day cash equity portfolio backtester with cash ledger, equity curve, and metrics.
   - `paper_portfolio.py`: Paper trading portfolio manager with complete state machine lifecycle.
3. **FastAPI Endpoints** (`backend/app/api/swing.py`):
   - `/api/swing/instruments`, `/api/swing/universes`, `/api/swing/watchlists`
   - `/api/swing/stocks/{instrument_key}/candles`, `/api/swing/stocks/{instrument_key}/indicators`
   - `/api/swing/scans/run`, `/api/swing/signals`
   - `/api/swing/strategies`, `/api/swing/backtests`
   - `/api/swing/portfolio`, `/api/swing/paper-orders`, `/api/swing/journal`
4. **Database Storage** (`backend/app/storage/database.py`):
   - Tables: `swing_watchlists`, `swing_watchlist_items`, `swing_scans`, `swing_signals`, `swing_backtest_runs`, `swing_backtest_trades`, `swing_paper_portfolios`, `swing_paper_positions`, `swing_paper_orders`.
5. **Frontend Workspace** (`frontend/src/components/swing/` & `App.tsx`):
   - Dedicated Swing Trading workspace navigation item and tabs.
   - Interactive Swing Dashboard, Stock Scanner with filter pills, Swing Chart with indicator overlays, Backtesting Cockpit with cost attribution, and Paper Portfolio.
6. **Testing & Quality Assurance**:
   - Comprehensive test suite for data, indicators, strategies, cost model, backtester, paper portfolio, and API endpoints.
   - All 138 existing regression tests passing.
   - Production Vite frontend build with 0 TypeScript/lint errors.

