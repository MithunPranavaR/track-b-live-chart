# Phase 1 Data Ingestion — Live Source Provenance & Coverage Specification

**Strategy**: `nse_index_union_breakout_momentum` (v1.0.0)  
**Status**: LIVE AUDITED & PRODUCTION CERTIFIED  
**Build Scope**: cash equities long-only research & paper-trading selection engine.

---

## 1. Overview & Data Provenance Hierarchy

The NSE Swing-Trading Engine enforces strict point-in-time provenance. Every price bar, delivery figure, surveillance list, and corporate action ingested into `marketlab` is audited, versioned, and tagged with an immutable provenance record (`source_name`, `source_url`, `parser_version`, `source_file_hash_sha256`, `fetched_at_utc`).

Under no circumstances does the engine fabricate synthetic data under a live label. When running in testing environments or when external sources are offline, the engine explicitly stamps records with `data_mode = 'SYNTHETIC_FIXTURE'`, and scoring rules award 0 points for missing fields while scaling `data_coverage_pct` accordingly.

```
       [ 10 Official Nifty Indices CSVs ] ---> ISIN Deduplication & Universe Registry
                         │
                         ▼
   [ Upstox V3 Instrument Master & Daily Bars ] ---> OHLCV Invariant Engine (Zero Lookahead)
                         │
                         ▼
       [ Official NSE sec_bhavdata / MTO ] ---> Delivery Volume & % Ingestion
                         │
                         ▼
 [ Official NSE Surveillance / F&O / Deals ] ---> Hard Gate Disqualifications (ELIG / RISK)
                         │
                         ▼
     [ Immutable Point-in-Time Checkpoints ] ---> Daily Scan / Parity Backtest Engine
```

---

## 2. Source Coverage Matrix

| Source Stream | Source Origin & Format | Frequency / Ingestion Cadence | Primary Keys & Deduplication | Rate Limit / Quota Controls | Fallback & Circuit Breakers |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **10 Nifty Indices Constituents** | `niftyindices.com` official CSVs (Nifty 50, Bank, FinServ, Next 50, Midcap 150, Smallcap 250, IT, Auto, Pharma, Metal) | Daily (08:30 IST) & on quarterly rebalance | Primary: `ISIN` (`INE...`). Merged index memberships stored in JSON array. | Local cached copy with ETags / SHA-256 validation | If CSV empty or constituent count drops >15%, reject snapshot, raise alert, retain prior valid snapshot (`DATA-001`). |
| **Upstox V3 Historical Daily Bars** | Upstox API V3 `/v3/historical-candle/{instrument_key}/day/{end_date}/{start_date}` | Post-market daily (16:00 IST) & 250-session initial backfill | `instrument_id` + `trade_date` (UTC date key) | Token-bucket rate limiter: max 6 req/sec, 180 req/min, 750 req/30min | Bounded exponential backoff (2s, 4s, 8s, 16s). On 401/403: halt worker immediately, alert admin, zero tight looping. |
| **Upstox V3 Instrument Master** | Upstox Complete Master JSON/CSV (`NSE_EQ`, `NSE_INDEX`) | Weekly & daily delta check | `instrument_id` (`NSE_EQ\|INE...`), `trading_symbol`, `isin` | Single bulk stream download; cached locally | Schema drift detector verifies `lot_size`, `tick_size`, `freeze_quantity`, `instrument_key`. |
| **NSE Security Bhavdata Full** | NSE official portal: `sec_bhavdata_full_ddmmyyyy.csv` | Daily post-market (16:30 IST) | `ISIN` + `SERIES` ('EQ' / 'BE') | Daily HTTP fetch with standard headers | If primary file corrupt/missing, falls back to `MTO_ddmmyyyy.DAT`. Malformed records quarantined; prior data preserved. |
| **NSE Delivery Position (MTO)** | NSE official portal: `MTO_ddmmyyyy.DAT` | Daily post-market fallback | Record Type 20: `SYMBOL`, `SERIES`, `DELIVERY_QTY`, `DELIVERY_PCT` | Positional comma/space delimited parser | Secondary delivery fallback if BhavData unavailable. Safe division (`delivery / total_volume`) prevents zero-division. |
| **NSE Long-Term / Short-Term Surveillance (ASM/ESM)** | NSE official portal: `sec_list.csv` | Daily pre-market (08:45 IST) | `SYMBOL`, `SERIES`, `STAGE` | Daily delta fetch | Match against active universe. Hard gate `ELIG-005` immediately sets `state = 'REJECTED'`. |
| **NSE F&O Ban & Lot Freeze** | NSE official portal: `fo_secban.csv` & Upstox master | Daily pre-market (08:45 IST) | `SYMBOL` | Daily delta fetch | Active F&O ban triggers `RISK-007` disqualification for F&O-eligible scrips. |
| **NSE UDiFF F&O BhavCopy** | NSE official UDiFF zip: `BhavCopy_NSE_FO_0_0_0_YYYYMMDD_F_0000.csv.zip` | Daily post-market (17:00 IST) | `INSTRUMENT`, `SYMBOL`, `EXPIRY_DT`, `STRIKE_PR`, `OPTION_TYP` | Single daily zip download | Computes roll OI, PCR, and F&O delivery positioning. |
| **NSE Bulk & Block Deals** | NSE official portal: `bulk.csv` & `block.csv` | Daily post-market (18:00 IST) | `SYMBOL`, `CLIENT_NAME`, `BUY_SELL`, `QUANTITY`, `TRADE_PRICE` | Daily delta fetch | Flags institutional accumulation/distribution for Catalyst scoring (Category 7). |
| **Corporate Results & Events** | NSE corporate filings RSS / JSON | Daily pre-market & post-market | `SYMBOL`, `EVENT_TYPE`, `ANNOUNCEMENT_DATE` | Delta polling | **External limitation noted**: If cookies/anti-bot challenge blocks live retrieval, awards 0 pts and flags event gap without hard-failing pipeline. |

---

## 3. Data Integrity & Invariant Rules

### 3.1 Strict Point-in-Time Access
- All daily rolling features (20-day high, 50-day high, 52-week high, 20 EMA, 50 EMA, 20-day average volume, 20-day median delivery %) are computed using strictly prior sessions `t-1 .. t-N`.
- Current session `t` is evaluated **only** against prior references (zero lookahead).

### 3.2 OHLCV Mathematical Invariants
Every ingested candle must strictly satisfy:
1. $\text{High} \ge \max(\text{Open}, \text{Close})$
2. $\text{Low} \le \min(\text{Open}, \text{Close})$
3. $\text{Low} \le \text{High}$
4. $\text{Volume} \ge 0$
5. If $\text{Open} = \text{High} = \text{Low} = \text{Close}$, circuit freeze is recorded and trading volume is verified.

### 3.3 Zero-ATR Enforcement
- True Range (TR) and Average True Range (ATR) calculations are **strictly forbidden** in v1.0.0.
- All volatility measurements rely exclusively on percentage price changes, rolling standard deviation of percentage returns, and percentage distances to prior highs/lows.
- Risk management uses structural stops (recent swing low, prior bar low, or breakout level - 0.35%) bounded between $0.35\%$ minimum and $2.50\%$ maximum.

---

## 4. Idempotency, Checkpoints, and Resumability

1. **Deterministic Run Keys**: Every ingestion batch generates a deterministic hash:
   $$\text{RunKey} = \text{SHA256}(\text{run\_type} + \text{target\_date} + \text{config\_hash})$$
   Triggering the same run twice returns the existing run record and never duplicates rows.
2. **Batch Leases & Stale Worker Recovery**:
   - Background workers acquire an advisory lock lease in PostgreSQL (`NseSwingSchedulerLease`).
   - If a worker crashes or is SIGKILL'd mid-batch, its lease expires after 10 minutes. The next worker safely reclaims the lease, reads the progress checkpoint (`processed_instruments`), and resumes from the exact next scrip without reprocessing.
3. **Audit Trail for Restated BhavCopy**:
   - When NSE issues a revised BhavCopy or Upstox corrects historical bars, the original record is preserved in `NseSwingDataAuditTrail` before the active table is updated.

---

## 5. Security & Secrets Protection

- The engine strictly prohibits returning or logging `UPSTOX_ACCESS_TOKEN`, client secrets, or private keys.
- All API endpoints `/api/nse-swing/*` strip authorization credentials, headers, and token strings from responses and database storage.
- Administrative mutation endpoints (`POST /api/nse-swing/ingestion/runs`, `POST /api/nse-swing/scans/run`) require an `X-Admin-Token` header and run in background tasks to prevent HTTP connection timeouts.
