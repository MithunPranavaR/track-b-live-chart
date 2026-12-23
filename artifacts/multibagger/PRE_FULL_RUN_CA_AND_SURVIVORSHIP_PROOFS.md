# Multibagger Lab — Pre-Full-Run Corporate-Action, Demerger & Pre-2020 BhavCopy Proofs

- **Generated UTC:** `2026-12-23T19:31:02.910442+00:00`
- **Splits:** PROVEN_INCLUDED_IN_UPSTOX (reverse via exact incremental_upstox_adj_factor to reconstruct actual whole shares; zero double-adjustment).
- **Bonuses:** PROVEN_INCLUDED_IN_UPSTOX (5/5 real NSE bonuses verified via incremental BhavCopy ratio, including stacked multi-CA IOC & VBL).
- **Rights:** MIXED_TERP_PROVEN (4/5 regular rights TERP-adjusted in Upstox; partly-paid RELIANCE 2020 unadjusted -> ALWAYS reverse exact incremental_upstox_adj_factor).
- **Demergers:** MIXED_BY_ERA (2016 CGPOWER->CROMPTON unadjusted; 2023 RELIANCE->JIOFIN adjusted 1.0491x). Solved via verified successor linking + DEMERGER_UNVALUED_EXCLUDED hard guard.
- **Pre-2020 BhavCopy:** RECOVERED_OFFICIAL_NSE_ARCHIVES (7/7 snapshots HTTP 200 incl. 2016-01-01).

## CGPOWER → CROMPTON (2016-01-01 → 2021-01-01) Demerger Fix Proof
- **Linked (`1 CGPOWER + 1 CROMPTON`):** Ending ₹217,570.44 (**2.18x**), replacing the unadjusted `-77%` false crash!
- **Unlinked Hard Guard:** Returns `DEMERGER_UNVALUED_EXCLUDED` (never enters any cohort unadjusted).

## Bonus Proofs (Incremental BhavCopy / Upstox Ratio)
| Symbol | Description | Raw Pre / Up Pre | Raw Ex / Up Ex | Incremental Factor | Expected | Proven in Upstox? |
|---|---|---:|---:|---:|---:|---|
| `BEL` | BEL Bonus 2:1 (1 old -> 3 new) | 3.0004 | 1.0 | **3.0004** | 3.0 | **True** |
| `RELIANCE` | RELIANCE Bonus 1:1 (1 old -> 2 new) | 2.0 | 1.0 | **2.0** | 2.0 | **True** |
| `BPCL` | BPCL Bonus 1:1 (1 old -> 2 new) | 2.0002 | 1.0 | **2.0002** | 2.0 | **True** |
| `IOC` | IOC Bonus 1:2 (2 old -> 3 new; stacked multi-CA) | 1.684 | 1.1208 | **1.5026** | 1.5 | **True** |
| `VBL` | VBL Bonus 1:2 (2 old -> 3 new; stacked later splits) | 7.5014 | 5.0003 | **1.5002** | 1.5 | **True** |

## Rights Proofs (Incremental BhavCopy / Upstox TERP Ratio)
| Symbol | Description | Raw Pre / Up Pre | Raw Ex / Up Ex | Incremental Factor | TERP-Adjusted in Upstox? |
|---|---|---:|---:|---:|---|
| `BHARTIARTL` | BHARTIARTL Rights 1:14 @ Rs 535 (TERP=1.0188x) | 1.0188 | 1.0 | **1.0188** | **True** |
| `SOUTHBANK` | SOUTHBANK Rights 1:4 @ Rs 22 (TERP=1.0886x) | 1.088 | 1.0 | **1.088** | **True** |
| `M&MFIN` | M&MFIN Rights 1:1 @ Rs 50 (TERP=1.6402x) | 1.6402 | 1.0 | **1.6402** | **True** |
| `PPLPHARMA` | PPLPHARMA Rights 5:46 @ Rs 81 (TERP=1.0241x) | 1.0241 | 1.0 | **1.0241** | **True** |
| `RELIANCE` | RELIANCE Rights 1:15 @ Rs 1257 (partly-paid; unadjusted) | 2.0982 | 2.0982 | **1.0** | **False** |

## Pre-2020 Official NSE BhavCopy Archive Recovery
| Snapshot Date | Status | Total Symbols | Mainboard (EQ/BE/BZ) | SME (SM/ST) | Unique ISINs |
|---|---|---:|---:|---:|---:|
| `2016-01-01` | `OK_CACHED` | 1528 | 1524 | 4 | 1528 |
| `2017-01-02` | `OK_CACHED` | 1595 | 1582 | 13 | 1595 |
| `2018-01-01` | `OK_CACHED` | 1733 | 1653 | 80 | 1733 |
| `2019-01-01` | `OK_CACHED` | 1714 | 1641 | 73 | 1714 |
| `2020-01-01` | `OK_CACHED` | 1728 | 1673 | 55 | 1728 |
| `2021-01-01` | `OK_CACHED` | 1812 | 1750 | 62 | 1812 |
| `2026-01-01` | `OK_CACHED` | 2961 | 2527 | 434 | 2961 |
