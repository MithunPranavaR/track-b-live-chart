# Equity Swing Trading Architecture Documentation
## Market Lab — Indian Cash Equity Delivery Engine (NSE)

### 1. Architectural Philosophy & Isolation

The Market Lab Equity Swing Trading module is built as an independent, institutional-grade systematic trading framework operating seamlessly alongside the existing intraday ORB framework. 

```mermaid
graph TD
    subgraph Data Layer
        UP[Upstox API / Raw Feed] --> Cache[Multi-Tier Provider Cache]
        Cache --> Daily[Daily Historical Candles]
        Daily --> Agg[Weekly / Monthly Aggregator]
        CA[Corporate Action Registry] --> Adj[Point-in-Time Price Adjuster]
        Daily --> Adj
    end

    subgraph Feature & Strategy Layer
        Adj --> IndEng[Indicator Engine: EMA, SMA, RSI, ATR, OBV, VWAP, Contraction]
        IndEng --> StratReg[40 Swing Strategy Registry]
        StratReg --> Scan[EOD Opportunity Scanner]
    end

    subgraph AI Intelligence Layer
        Scan --> AIOrch[AI Specialist Orchestrator]
        AIOrch --> MktA[Market Intelligence]
        AIOrch --> TechA[Technical Analyst]
        AIOrch --> CntrA[Counter-Thesis Analyst]
        AIOrch --> Rep[Structured Research Report]
    end

    subgraph Execution & Risk Layer
        Rep --> OppLife[Opportunity Lifecycle Engine]
        OppLife --> RiskEng[Risk & Sizing Engine]
        RiskEng --> Backtest[Portfolio Backtester]
        RiskEng --> Paper[Cash Delivery Paper Trading Engine]
    end

    subgraph Presentation Layer
        Backtest --> UI[React Frontend: Swing Workspace]
        Paper --> UI
        Scan --> UI
    end
```

#### Core Architectural Principles:
1. **Zero Contamination**: The swing trading module lives strictly under `backend/app/services/swing/`, `backend/app/api/swing.py`, and database tables prefixed with `swing_`. Intraday ORB strategies (`OrbBaselineStrategy`, `v2`, `v2.2`, `v2.3`), intraday live WebSockets, and chart components operate completely untouched.
2. **Deterministic Causal Execution**: All feature calculations, indicator pipelines, and backtest loops use strictly causal historical data. For any decision made at Day $T$ close, fills execute at Day $T+1$ Open with realistic slippage and gap checks.
3. **Institutional Realism**:
   - Exact effective-dated Indian statutory delivery costs (STT 0.1%, Stamp Duty 0.015%, SEBI ₹10/cr, NSE transaction charges ₹306.99/cr, IPFT ₹0.01/cr, GST 18%, Broker DP ₹20/₹13).
   - Point-in-time corporate action adjustments (splits, bonuses) on raw OHLCV series.
   - Integer-share sizing with structural stops (never synthetic tightening), 30% sector concentration caps, and cash reservation for pending orders.
4. **Strict Safety Boundary**: The platform operates as a decision-support, research, and paper-trading intelligence environment. Zero broker live order execution APIs (no order placement, modification, cancellation, or GTT creation) are enabled.

---

### 2. Module Components & Topology

#### A. Data & Universe Service (`universe.py`, `data_service.py`)
- Manages 2,754 active NSE equity instruments categorized across NIFTY 50, NIFTY NEXT 50, NIFTY MIDCAP 100, NIFTY SMALLCAP 100, and NIFTY 500.
- Implements multi-tier caching (memory + disk) with provider-aware cache keys.
- Surfaces explicit survivorship bias disclosures (`SURVIVORSHIP_BIAS_DISCLOSURE`) and reconstitution schedules.

#### B. Corporate Actions Engine (`corporate_actions.py`)
- Maintains an append-only registry of corporate actions (`SPLIT`, `BONUS`, `DIVIDEND`, `RIGHTS`, `MERGER_DEMERGER`).
- Applies backward-adjusted ratio series to raw candles point-in-time.
- Flags unexplained overnight price discontinuities ($\ge 20\%$) to prevent unadjusted corporate action artifacts from distorting quantitative signals.

#### C. Quantitative Feature & Indicator Engine (`indicators.py`)
- Computes trend filters: SMA (20, 50, 200), EMA (9, 21, 50).
- Momentum & Volatility: RSI (14, 2), Average True Range (14), Bollinger Bands (20, 2), Bollinger %B, Annualized Historical Volatility (20-day close-to-close log returns).
- Volume & Liquidity: 20-day Volume SMA, Volume Expansion Ratios, On-Balance Volume (OBV), 20-day Average Daily Volume (ADV).
- Structure: Donchian Channels (20, 50), Multi-pivot Support & Resistance Zones, Anchored VWAP, and Volatility Contraction Pattern (VCP) stage detectors.

#### D. 40 Systematic Strategies Registry (`strategies.py`)
Categorized into 8 distinct quantitative families:
1. **Trend Following**: 50/200 Golden Cross, 20/50 EMA Momentum, Stage 2 Mark Minervini Trend Template, Dual Moving Average Alignment, Supertrend Delivery Rider.
2. **Breakout Strategies**: Volatility Contraction Pattern (VCP), 52-Week High Breakout, 20-Day Donchian Breakout, Multi-Month Resistance Breakout, High-Volume Base Breakout.
3. **Momentum Strategies**: Nifty 500 Relative Strength Momentum, Relative Momentum Index (RMI), Sector Leader Momentum Rotation, RSI-14 Momentum Continuation, Dual Momentum (Absolute + Relative).
4. **Mean Reversion**: RSI-2 Connors Mean Reversion, Bollinger Band Mean Reversion, 200-SMA Mean Reversion Stretch, Inside Bar NR7 Compression Reversal, Oversold Trend Pullback.
5. **Price Action & Structure**: Wyckoff Accumulation Spring, Higher-High Higher-Low Trend Structure, Double Bottom with Bullish Divergence, Cup-and-Handle Pattern, Range Compression & Expansion.
6. **Volume & Liquidity**: Volume Spread Analysis (VSA) Stopping Volume, Volume Dry-Up Reversal, Smart Money Accumulation (OBV Divergence), Pocket Pivot Volume Signature, Liquidity Pocket Sweep.
7. **Fundamental & Event-Driven**: Post-Earnings Announcement Drift (PEAD), Low PE High ROE Dividend Aristocrat, High-Growth PEG Undervaluation, Promoters Increasing Stake Momentum, Debt Reduction Cash Flow Turnaround.
8. **Advanced Quantitative**: Statistical Arbitrage Sector Pairs, Multi-Factor Composite Alpha, Machine Learning LightGBM Feature Classifier, Adaptive Volatility Regime Sizing, Cross-Sectional Momentum Factor.

#### E. Risk & Portfolio Sizing Engine (`risk_engine.py`)
- Strict risk budgeting: 0.5% max equity risk per trade.
- Maximum single stock position: 15% of equity.
- Maximum sector allocation: 30% of portfolio equity (with explicit `UNCLASSIFIED` sector containment).
- Maximum open concurrent positions: 8.
- Average Daily Volume (ADV) participation limit: 1% max of 20-day ADV to prevent market impact.
- Structural Stop Guarantee: Trades with structural stop loss distance $> 8.0\%$ are rejected outright; stops are never artificially clamped to satisfy sizing.
- Cash Reservation: Open pending orders reserve allocated capital to prevent portfolio over-commitment.

#### F. Authoritative Portfolio Backtester (`backtester.py`)
- Full Day $T \to \text{Day } T+1$ Open simulation.
- Configurable overnight gap filter (`max_entry_gap_pct`) with structured rejection audits (`ENTRY_GAP_EXCEEDED`).
- Gap stop-loss realism: fills at Open if opening price breaches stop loss.
- Gap target realism: fills at Open if opening price exceeds target.
- Ambiguous intraday collision tracking: conservative stop-first assumption with audit logging.
- Reproducibility hashing: generates SHA256 parameter hashes and captures exact strategy configuration snapshots with every run.

#### G. AI-Native Specialist Research System (`ai_research.py`)
- 8-agent collaborative analysis architecture.
- Enforces strict read-only execution boundaries.
- Synthesizes technical, market regime, volume, and adversarial counter-theses into structured `StockResearchReport` artifacts.

#### H. Opportunity Lifecycle Engine (`opportunity_engine.py`)
- Formal 15-state opportunity lifecycle (`DISCOVERED`, `EVALUATING`, `ANALYZED`, `QUALIFIED`, `PENDING_APPROVAL`, `ORDER_STAGED`, `ACTIVE`, `SCALING_OUT`, `EXIT_PENDING`, `CLOSED`, `REJECTED`, `EXPIRED`, `CANCELLED`, `INVALIDATED`, `ARCHIVED`).
- Automatic deduplication and strategy conflict resolution.

---

### 3. Database Schema Overview

PostgreSQL tables dedicated to the swing trading module:
- `swing_universe`: Active NSE instrument master and metadata.
- `swing_watchlists`: User and algorithmic watchlists with tag metadata.
- `swing_corporate_actions`: Verified historical and scheduled corporate actions.
- `swing_opportunities`: Lifecycle-tracked opportunities and candidate signals.
- `swing_research_reports`: Persisted AI analyst research outputs and evidence trails.
- `swing_backtest_runs`: Reproducible backtest runs, parameters, metrics, and trades.
- `swing_paper_portfolios`: Simulated cash delivery accounts with cash reservation.
- `swing_paper_positions`: Active and historical closed swing positions with fee breakdowns.
- `swing_paper_orders`: Staged, pending, filled, and cancelled delivery orders.

---

### 4. API Endpoints Reference

All swing trading endpoints reside under `/api/swing/`:
- `GET /api/swing/universe`: Query instrument master and predefined indices.
- `GET /api/swing/watchlists`, `POST /api/swing/watchlists`: Watchlist management.
- `GET /api/swing/strategies`: List all 40 registered strategies with role classifications.
- `GET /api/swing/strategies/{strategy_id}`: Inspect strategy logic, parameters, and metadata.
- `POST /api/swing/scanner/run`: Execute EOD scanner across specified universe and strategies.
- `GET /api/swing/research/{symbol}`: Trigger and fetch AI specialist multi-agent analysis report.
- `GET /api/swing/opportunities`: Query active swing opportunities across lifecycle states.
- `POST /api/swing/opportunities/{opportunity_id}/reject`: Explicitly reject candidate with audit note.
- `POST /api/swing/backtests/run`: Execute multi-instrument portfolio backtest.
- `POST /api/swing/backtests/gap-sensitivity`: Run 5-threshold gap sensitivity research study.
- `GET /api/swing/paper/portfolio`: Fetch live paper portfolio state, reserved cash, and positions.
- `POST /api/swing/paper/orders`: Stage paper-trading delivery order with cash reservation.
- `GET /api/swing/corporate-actions/{symbol}`: Query corporate actions and price adjustment factors.
