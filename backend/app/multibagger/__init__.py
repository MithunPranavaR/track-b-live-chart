"""Isolated NSE 5-Year Multibagger Wealth Creation Research & Discovery Engine (`NSE_MULTIBAGGER_5Y_RESEARCH`).

STRICT GOVERNANCE & ISOLATION:
- Completely isolated from `SWING_CNC_1_TO_5_SESSIONS`, frozen v3.0 scoring/config,
  `RF_GATES_V1_STRICT`, swing risk controls, and the sealed swing holdout (`2026-07-01..2026-12-18`).
- Dedicated PostgreSQL tables (`mb_*`, migration v26) and dedicated API prefix (`/api/multibagger`).
- Zero live broker order execution routes.
"""

MULTIBAGGER_PROFILE = "NSE_MULTIBAGGER_5Y_RESEARCH"
MULTIBAGGER_VERSION = "1.0.0-step1"
