"""Environment-based settings; broker credentials are backend-only."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

_BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(_BACKEND_DIR / ".env", override=False)

APP_ENV = os.getenv("APP_ENV", "development")
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
FRONTEND_ORIGIN = os.getenv("FRONTEND_ORIGIN", "http://localhost:5173")
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg://marketlab:marketlab_local_only@localhost:5432/marketlab",
)
DEMO_SESSION_DATE = os.getenv("DEMO_SESSION_DATE", "2026-10-14")

# demo is the safe default. Set MARKET_DATA_MODE=upstox only after configuring a
# local backend/.env Analytics Token. No VITE_* secret is used or supported.
MARKET_DATA_MODE = os.getenv("MARKET_DATA_MODE", "demo").strip().lower()
UPSTOX_ACCESS_TOKEN = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
UPSTOX_API_BASE_URL = os.getenv("UPSTOX_API_BASE_URL", "https://api.upstox.com").rstrip("/")
UPSTOX_INSTRUMENT_MASTER_URL = os.getenv(
    "UPSTOX_INSTRUMENT_MASTER_URL",
    "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz",
).strip()
UPSTOX_HTTP_TIMEOUT_SECONDS = float(os.getenv("UPSTOX_HTTP_TIMEOUT_SECONDS", "15"))

# PostgreSQL connection pool & bounded worker settings
DB_POOL_SIZE = max(1, int(os.getenv("DB_POOL_SIZE", "10")))
DB_MAX_OVERFLOW = max(0, int(os.getenv("DB_MAX_OVERFLOW", "20")))
DB_POOL_TIMEOUT = max(1.0, float(os.getenv("DB_POOL_TIMEOUT", "15")))
DB_POOL_RECYCLE = max(60, int(os.getenv("DB_POOL_RECYCLE", "1800")))
BACKTEST_MAX_CONCURRENT_WORKERS = max(1, int(os.getenv("BACKTEST_MAX_CONCURRENT_WORKERS", "8")))

# Diagnostics security settings: enabled by default only in local/dev/test contexts
_DEFAULT_DIAG_ENABLED = "true" if APP_ENV.strip().lower() in {"development", "dev", "local", "test"} else "false"
DIAGNOSTICS_ENABLED = os.getenv("DIAGNOSTICS_ENABLED", _DEFAULT_DIAG_ENABLED).strip().lower() in {"1", "true", "yes", "on"}
DIAGNOSTICS_ADMIN_TOKEN = os.getenv("DIAGNOSTICS_ADMIN_TOKEN", "").strip()

if MARKET_DATA_MODE not in {"demo", "upstox"}:
    # Fail safe: an unexpected value must never silently select real data or fall
    # back from a requested real-data mode to demo candles.
    MARKET_DATA_MODE = "demo"

# NSE Swing-Trading Stock Selection Engine — isolated ingestion & scheduler settings
INGESTION_ENABLED = os.getenv("INGESTION_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}
INGESTION_DATABASE_REQUIRED = os.getenv("INGESTION_DATABASE_REQUIRED", "true").strip().lower() in {"1", "true", "yes", "on"}
INGESTION_MAX_WORKERS = max(1, min(8, int(os.getenv("INGESTION_MAX_WORKERS", "4"))))
INGESTION_BATCH_SIZE = max(5, min(100, int(os.getenv("INGESTION_BATCH_SIZE", "25"))))
INGESTION_REQUEST_TIMEOUT_SECONDS = max(3.0, float(os.getenv("INGESTION_REQUEST_TIMEOUT_SECONDS", "15")))
INGESTION_MAX_RETRIES = max(0, min(5, int(os.getenv("INGESTION_MAX_RETRIES", "3"))))
INGESTION_BACKFILL_SESSIONS = max(253, int(os.getenv("INGESTION_BACKFILL_SESSIONS", "300")))
INGESTION_REQUIRED_SESSIONS_FOR_252D = 253
INGESTION_PREFERRED_SESSIONS = 300
INGESTION_MINIMUM_HISTORY_SESSIONS = max(50, int(os.getenv("INGESTION_MINIMUM_HISTORY_SESSIONS", "200")))
INGESTION_RECENT_OVERLAP_SESSIONS = max(1, int(os.getenv("INGESTION_RECENT_OVERLAP_SESSIONS", "3")))
INGESTION_EOD_START_IST = os.getenv("INGESTION_EOD_START_IST", "15:45").strip()
INGESTION_EOD_CUTOFF_IST = os.getenv("INGESTION_EOD_CUTOFF_IST", "19:30").strip()
INGESTION_ADMIN_TOKEN = os.getenv("INGESTION_ADMIN_TOKEN", "").strip()

# Phase 6 RBAC, Build Identity & Backup Encryption Settings (V1 paper-only; zero broker order tokens)
APP_BUILD_ID = os.getenv("APP_BUILD_ID", "v1.0.0-phase6").strip()
RBAC_ADMIN_TOKEN = os.getenv("RBAC_ADMIN_TOKEN", "").strip()
RBAC_APPROVER_TOKEN = os.getenv("RBAC_APPROVER_TOKEN", "").strip()
RBAC_OPERATOR_TOKEN = os.getenv("RBAC_OPERATOR_TOKEN", "").strip()
RBAC_ANALYST_TOKEN = os.getenv("RBAC_ANALYST_TOKEN", "").strip()
BACKUP_ENCRYPTION_KEY = os.getenv("BACKUP_ENCRYPTION_KEY", "").strip()
MARKETLAB_API_TOKEN = os.getenv("MARKETLAB_API_TOKEN", "").strip()

# Shared NSE Swing Engine Caching Settings (Redis optional; safe bounded in-process LRU+TTL fallback)
REDIS_URL = os.getenv("REDIS_URL", "").strip()
NSE_SWING_CACHE_MAX_ENTRIES = max(256, int(os.getenv("NSE_SWING_CACHE_MAX_ENTRIES", "4096")))
NSE_SWING_CACHE_MAX_MB = max(16, int(os.getenv("NSE_SWING_CACHE_MAX_MB", "64")))



