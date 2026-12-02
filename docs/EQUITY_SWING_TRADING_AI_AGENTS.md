# AI Specialist Research System — Equity Swing Trading

## 1. Architectural Overview

The Equity Swing Trading module integrates an AI-native specialist research architecture designed to provide institutional-grade qualitative and quantitative triangulation for candidate swing trades before order commitment.

```mermaid
graph TD
    Cand[Discovered Opportunity / Setup] --> Orch[Research Orchestrator]
    Orch --> Mkt[Market Intelligence Analyst]
    Orch --> Tech[Technical Analyst]
    Orch --> Fund[Equity Analyst]
    Orch --> Event[Events Analyst]
    Orch --> Strat[Strategy Analyst]
    Orch --> Perf[Performance Analyst]
    
    Mkt --> Evidence[Evidence Aggregator]
    Tech --> Evidence
    Fund --> Evidence
    Event --> Evidence
    Strat --> Evidence
    Perf --> Evidence
    
    Evidence --> Counter[Counter-Thesis Analyst]
    Counter --> Synth[Synthesis & Conviction Engine]
    Synth --> Report[Structured StockResearchReport]
    Report --> OppLifecycle[Opportunity Lifecycle: ANALYZED]
```

---

## 2. Agent Specialization & Responsibilities

The system defines 8 specialized research agents:

### 1. Research Orchestrator (`ResearchOrchestrator`)
- Coordinates the dispatch of sub-analysts across registered symbol data.
- Enforces strict read-only execution boundaries.
- Assembles itemized evidence, detects conflicting signals, and calculates composite confidence and conviction scores.

### 2. Market Intelligence Analyst (`MarketIntelligenceAnalyst`)
- Analyzes broader market regimes (NIFTY 50 trend, benchmark relative strength, India VIX volatility environment).
- Flags headwinds when market breadth is deteriorating or index is below key moving averages.

### 3. Technical Analyst (`TechnicalAnalyst`)
- Evaluates multi-timeframe moving averages (50 SMA, 200 SMA secular trend).
- Inspects momentum oscillators (RSI-14 overbought/oversold boundaries).
- Gauges volume characteristics (20-day volume expansion/contraction ratios).
- Identifies support/resistance pivot levels and ATR expansion cycles.

### 4. Equity Analyst (`EquityAnalyst`)
- Evaluates business fundamentals, earnings growth momentum, and valuation context where authoritative data is available.
- Classifies industry peer standing and sector strength.

### 5. Events & Catalyst Analyst (`EventsAnalyst`)
- Scans corporate action schedules, dividend record dates, bonus/split announcements, and quarterly earnings dates.
- Warns against entry immediately preceding binary events (e.g. within 2 sessions of earnings release).

### 6. Strategy Analyst (`StrategyAnalyst`)
- Verifies exact strategy setup rules (e.g., VCP contraction stages, Donchian breakout channel boundaries, pullback MA touches).
- Confirms whether setup satisfies directional criteria and clean structural stop placements.

### 7. Counter-Thesis Analyst (`CounterThesisAnalyst`)
- Performs adversarial review on proposed trades.
- Actively searches for failure modes: overhead resistance, declining volume on breakout, extended momentum, or adverse market divergence.
- Explicitly lists risks that could invalidate the trade hypothesis.

### 8. Performance & Risk Analyst (`PerformanceAnalyst`)
- Verifies historical expectancy and win rates of the strategy on the specific instrument and sector.
- Audits risk-reward geometry and confirms strict 0.5% capital at risk constraints.

---

## 3. Strict Read-Only Security Boundary

> [!CAUTION]
> **Broker Isolation**: Research agents possess **zero broker execution capabilities**. Under no circumstances can agents place, modify, or cancel orders on broker APIs. All analysis operates on immutable historical OHLCV data, computed indicators, and point-in-time corporate action registries.

1. **No External Side Effects**: The AI research pipeline is strictly an analytical advisory layer.
2. **Immutable Inputs**: Price and indicator dictionaries are read-only views.
3. **Structured Schemas**: All findings are output as typed Pydantic models (`StockResearchReport`, `EvidenceItem`) with transparent scoring formulas and traceable evidence IDs (`EV_TECH_*`, `EV_MKT_*`, `EV_ADV_*`).

---

## 4. Structured Output Schema

Each analysis generates a comprehensive report adhering to the following data contract:

```json
{
  "symbol": "RELIANCE",
  "generated_at": 1741520000,
  "overall_sentiment": "BULLISH",
  "conviction_score": 0.82,
  "summary": "Technical trend is strong with price above 200 SMA and volume surge...",
  "primary_catalysts": [
    "Trading above 50/200-day moving averages confirming secular uptrend",
    "Volume surge: 1.8x 20-day average on breakout"
  ],
  "primary_risks": [
    "Overhead pivot resistance within 2.5%",
    "Counter-thesis: Prior swing high rejection risk"
  ],
  "evidence": [
    {
      "evidence_id": "EV_TECH_a1b2c3",
      "source_agent": "Technical Analyst",
      "category": "TECHNICAL",
      "claim": "Price ₹2,950 is trading above 200 SMA (₹2,720), confirming secular uptrend.",
      "sentiment": "BULLISH",
      "confidence": 0.85,
      "data_source": "200-day Simple Moving Average"
    }
  ],
  "disclosures": {
    "execution_boundary": "STRICTLY_READ_ONLY",
    "advisory_status": "DECISION_SUPPORT_ONLY"
  }
}
```

---

## 5. Lifecycle Integration

The Research Engine powers the Opportunity Lifecycle:
1. `DISCOVERED`: Scanner flags a technical setup meeting strategy criteria.
2. `EVALUATING`: AI agents gather and compute multi-perspective evidence.
3. `ANALYZED`: The `StockResearchReport` is generated. If conviction $\ge 0.60$ and adversarial counter-thesis does not flag fatal flaws, the opportunity transitions to `QUALIFIED`.
4. `QUALIFIED`: Passed to the Risk Engine for position sizing, gap-risk evaluation, and pending order reservation.

