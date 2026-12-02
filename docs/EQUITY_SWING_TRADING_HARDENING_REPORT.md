# Equity Swing Trading Module — Hardening & Quantitative Correctness Report
**Project**: Market Lab | Cash-Equity Swing Module (NSE)  
**Date**: November 9, 2026  
**Status**: Verification Complete | All 152 Backend Tests Passing | Production Build Clean  

---

## Executive Summary

Phase 0.5 audit and hardening was executed to transition the cash-equity Swing Trading Module from an initial beta implementation to an institutional-grade, quantitatively sound, operationally hardened system. 

Critical improvements were implemented across seven key subsystems:
1. **Statutory Delivery Cost Engine**: Upstox flat ₹20 brokerage, ₹20 DP charges (+18% GST = ₹23.60), and effective-dated NSE transaction fee schedules from exchange circulars across 2022–2026.
2. **Strategy Mathematical Integrity**: Authentic Volatility Contraction Pattern (VCP) detection verifying prior advance ($\ge 12\%$), progressive tightening ($C_1 > C_2$), and volume dry-up; Bollinger Band price penetration for RSI(2); unambiguous percentage-point excess returns for Relative Strength.
3. **Strategy-Specific Scoring**: Replaced generic 7-pillar composite scoring with dedicated, strategy-tailored scoring models (0–100) that fairly evaluate mean reversion, breakout, and pullback styles without cross-strategy distortion.
4. **Structural Stop Preservation**: The risk engine and strategies strictly preserve structural invalidation stops. Setups exceeding risk thresholds are rejected outright rather than silently tightened.
5. **Execution Simulation Realism**: Realistic Day T completed bar $\to$ Day T+1 Open fills, overnight gap validation (2.5% max entry gap), stop-loss execution at Open during gap-downs, target execution at Open during gap-ups, and conservative collision tracking.
6. **Sector & ADV Constraints**: Enforced 30% sector concentration caps, 1% ADV volume participation limits, and cash reservation for pending orders.
7. **Paper Trading Workflow Consistency**: Cleanly separated manual orders from strategy-generated pending orders, with one-way ratchet trailing stops and date-aware delivery cost accounting.

---

## 1. Audit Matrix & Findings

| Audit Dimension | Initial Implementation Issue | Root Cause | Implemented Hardening | Verification Status |
| :--- | :--- | :--- | :--- | :--- |
| **Delivery Cost Model** | Outdated NSE transaction fee rate, generic percentage brokerage, missing IPFT charges. | Incomplete circular reconciliation. | Effective-dated schedule matching NSE circulars (NSE/F&A/66731). Flat ₹20 Upstox delivery brokerage, ₹20 DP charges + 18% GST. | Verified across 4 historical dates in [`test_effective_dated_nse_transaction_charge_rates`](file:///d:/Repository/track-b-live-chart/backend/tests/test_swing_trading.py#L90-L109). |
| **VCP Pattern Detection** | Simple 20-day high breakout labeled as VCP without contraction structure. | Volatility filter lacked structural contraction analysis. | Developed [`detect_vcp_pattern`](file:///d:/Repository/track-b-live-chart/backend/app/services/swing/strategies.py#L162-L225) requiring $\ge 12\%$ prior impulse, $C_1 > C_2$, and volume dry-up. | Verified with synthetic series in [`test_vcp_pattern_detection`](file:///d:/Repository/track-b-live-chart/backend/tests/test_swing_trading.py#L278-L310). |
| **Opportunity Scoring** | Scanner overwrote strategy signals with a generic 7-pillar model that penalized mean-reversion setups. | Monolithic scoring function in scanner. | Delegated scoring to strategy-specific scoring engines (0–100) in [`strategies.py`](file:///d:/Repository/track-b-live-chart/backend/app/services/swing/strategies.py). | Verified in [`test_strategy_specific_scoring`](file:///d:/Repository/track-b-live-chart/backend/tests/test_swing_trading.py#L312-L325). |
| **Risk & Stop Sizing** | Potential risk of silently tightening stops when structural stop exceeded risk budget. | Tradeoff between position eligibility and stop placement. | Hard rejection if structural stop distance $> 8.0\%$. Preserves thesis invalidation level without distortion. | Verified in [`test_risk_engine_never_silently_tightens_excessive_stop`](file:///d:/Repository/track-b-live-chart/backend/tests/test_swing_trading.py#L249-L262). |
| **Sector Allocation** | Portfolio risk lacked hard sector concentration limits. | Only single-stock and aggregate portfolio limits were enforced. | Enforced 30% sector concentration ceiling in [`SwingRiskEngine`](file:///d:/Repository/track-b-live-chart/backend/app/services/swing/risk_engine.py). | Verified in [`test_risk_engine_enforces_sector_cap`](file:///d:/Repository/track-b-live-chart/backend/tests/test_swing_trading.py#L264-L275). |
| **Backtester Realism** | Overnight opening gaps were filled at theoretical stop/target levels rather than actual open. | Idealized execution assumption. | If market opens below stop, fills at Open. If market opens above target, fills at Open. Gap-ups $> 2.5\%$ rejected. | Verified in [`SwingBacktester`](file:///d:/Repository/track-b-live-chart/backend/app/services/swing/backtester.py) and test suite. |
| **Paper vs Backtest** | Paper orders lacked cash reservation for Day T+1 pending orders and immediate execution vs queued execution separation. | Single order placement path. | Implemented [`queue_strategy_order`](file:///d:/Repository/track-b-live-chart/backend/app/services/swing/paper_portfolio.py#L244-L281) with `reserved_capital` and `execute_session_open`. | Verified in [`test_paper_portfolio_lifecycle_and_cash_reservation`](file:///d:/Repository/track-b-live-chart/backend/tests/test_swing_trading.py#L351-L388). |

---

## 2. Invariant & Regression Protection

The architectural invariants were strictly adhered to:
1. **Intraday ORB Untouched**: Zero changes made to `OrbBaselineStrategy`, `OrbVersion2Strategy`, `OrbVersion2_2Strategy`, `OrbVersion2_3Strategy`, or any intraday backtester code.
2. **Read-Only Upstox Provider**: No live order placement, modification, cancellation, or GTT endpoints were introduced.
3. **Isolated Swing Namespace**: All backend swing logic resides strictly in `backend/app/services/swing/`, `backend/app/api/swing.py`, and `swing_` database tables.
4. **Test Suite Integrity**: Full test suite expanded from 147 to 152 tests, with 100% passing across the codebase.

---

## 3. Verification Commands & Exit Status

```bash
# Backend Test Suite
pytest backend/tests -o pythonpath=backend
# Result: 152 passed, 1 warning in 24.14s (Exit Code: 0)

# Frontend Production Build
cd frontend; npm run build
# Result: built in 4.76s (Exit Code: 0)
```

