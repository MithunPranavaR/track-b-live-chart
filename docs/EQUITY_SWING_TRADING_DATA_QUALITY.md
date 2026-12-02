# Equity Swing Trading — Data Quality, Corporate Actions & Universe Integrity
**Project**: Market Lab | Cash-Equity Swing Module  
**Date**: November 9, 2026  

---

## 1. Upstox V3 Daily Candle Ingestion & Verification

### Structural OHLCV Invariants
All ingested daily, weekly, and monthly candles pass strict mathematical sanity checks via [`validate_ohlcv_candle`](file:///d:/Repository/track-b-live-chart/backend/app/services/swing/data_service.py#L18-L38):
1. Timestamp $T > 0$.
2. All prices $\text{Open}, \text{High}, \text{Low}, \text{Close} > 0$ and finite.
3. $\text{High} \ge \max(\text{Open}, \text{Close}, \text{Low})$.
4. $\text{Low} \le \min(\text{Open}, \text{Close}, \text{High})$.
5. $\text{Volume} \ge 0$.

### Multi-Timeframe Candle Derivation
Weekly and monthly candles are strictly causal and synthesized from validated daily candles:
- **Weekly**: Aggregated Monday-to-Friday bars using calendar week indexing (`isocalendar`).
- **Monthly**: Aggregated from the first trading session of the calendar month to the last.

---

## 2. Corporate Actions & Price Adjustments

### Disclosure & Warning
> [!WARNING]
> Historical daily OHLCV series provided by market broker APIs (Upstox) may represent raw traded prices.
> Unadjusted historical prices around corporate action ex-dates (e.g. stock splits, bonus issues, capital reorganizations) exhibit artificial price drops that can distort indicators (moving averages, Donchian channels, ATR) and simulate false breakouts or stops.

### Mitigation in Market Lab
1. **Backtest Transparency**: Every backtest result includes explicit metadata: `RAW_OHLCV_DISCLOSURE`.
2. **Scanner Sanity Bounds**: Single-day price jumps exceeding $25\%$ without news or volume triggers are audited.
3. **Point-in-Time Verification**: Backtest outputs explicitly advise verification against NSE corporate action circulars prior to capital allocation.

---

## 3. Stock Universe & Survivorship Bias

### Constituent Snapshot Status
The current stock universe is loaded from the official NSE equity master (`NSE.json.gz`), containing active `NSE_EQ` equities:
- **NIFTY 50**: Official 50 bluechip equities.
- **NIFTY 100**: Top 100 liquid leaders.
- **Custom Watchlists**: User-curated baskets.

### Survivorship Bias Notice
> [!IMPORTANT]
> Running multi-year backtests (e.g., 2022–2026) using the current 2026 constituent list introduces **survivorship bias**.
> Companies that were removed from the index, delisted, or suffered bankruptcy during 2022–2025 are excluded from the universe. Conversely, companies added recently are evaluated historically before they were index members.
> Backtest reports explicitly disclose: `CURRENT_UNIVERSE_ONLY`.

