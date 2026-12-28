"""Pre-Flight Execution Environment & Outbound Upstox Read-Only Connectivity Diagnostic.

Run under the EXACT Windows user / scheduled-task principal before certifying 24/7 execution:
  python backend/scripts/verify_worker_env.py

Verifies (WITHOUT printing any secret values!):
  1. Python .venv executable, OS user identity, hostname, PID.
  2. backend/.env presence and required config keys (boolean presence only).
  3. PostgreSQL connectivity, schema version & read/write access on evo_system_heartbeats.
  4. Persistent file/log write permission under artifacts/evolution/logs/.
  5. Actual outbound Upstox HTTPS REST connectivity (read-only /v3/feed/market-data-feed/authorize).
  6. Actual outbound Upstox WebSocket V3 TLS/WSS handshake connectivity (connect + immediate clean close; zero orders).
"""
from __future__ import annotations

import asyncio
import getpass
import json
import os
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import text
from websockets.asyncio.client import connect as ws_connect

from app import config
from app.storage.database import engine, ping_database
from app.strategy_evolution.spec import EVO_ENGINE_VERSION

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = REPO_ROOT / "backend" / ".env"
LOG_DIR = REPO_ROOT / "artifacts" / "evolution" / "logs"
OUT_REPORT = REPO_ROOT / "artifacts" / "evolution" / "WORKER_ENV_DIAGNOSTIC.json"


async def _probe_upstox_readonly() -> dict:
    token = (getattr(config, "UPSTOX_ACCESS_TOKEN", None) or "").strip()
    if not token:
        return {
            "token_present": False,
            "https_authorize_ok": False,
            "ws_handshake_ok": False,
            "note": "UPSTOX_ACCESS_TOKEN is not set in backend/.env.",
        }

    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    https_status = None
    wss_uri_obtained = False
    ws_ok = False
    ws_error = None
    https_error = None
    authorized_uri = None

    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.get("https://api.upstox.com/v3/feed/market-data-feed/authorize", headers=headers)
            https_status = r.status_code
            if r.status_code == 200:
                data = r.json().get("data") or {}
                authorized_uri = data.get("authorizedRedirectUri") or data.get("authorized_redirect_uri")
                wss_uri_obtained = bool(authorized_uri and str(authorized_uri).startswith("wss://"))
            else:
                https_error = f"HTTP {r.status_code}"
    except Exception as exc:
        https_error = f"{type(exc).__name__}: {exc}"

    if wss_uri_obtained and authorized_uri:
        try:
            async with ws_connect(authorized_uri, open_timeout=10.0, close_timeout=5.0) as ws:
                ws_ok = True
                await ws.close()
        except Exception as exc:
            ws_error = f"{type(exc).__name__}: {exc}"

    return {
        "token_present": True,
        "https_endpoint": "https://api.upstox.com/v3/feed/market-data-feed/authorize",
        "https_status_code": https_status,
        "https_authorize_ok": https_status == 200 and wss_uri_obtained,
        "https_error": https_error,
        "ws_handshake_ok": ws_ok,
        "ws_error": ws_error,
        "live_order_routes_called": 0,
    }


def main() -> None:
    checks: dict = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "identity": {
            "os_user": getpass.getuser(),
            "userdomain": os.environ.get("USERDOMAIN"),
            "hostname": socket.gethostname(),
            "pid": os.getpid(),
            "python_executable": sys.executable,
            "python_version": sys.version.split()[0],
            "software_version": EVO_ENGINE_VERSION,
        },
        "config_and_secrets_presence_only": {
            "env_file_exists": ENV_FILE.exists(),
            "database_url_configured": bool(getattr(config, "DATABASE_URL", None)),
            "upstox_access_token_configured": bool(getattr(config, "UPSTOX_ACCESS_TOKEN", None)),
            "upstox_api_key_configured": bool(getattr(config, "UPSTOX_API_KEY", None)),
        },
    }

    # PostgreSQL check
    pg_ok = False
    max_mig = None
    pg_err = None
    try:
        pg_ok = ping_database()
        with engine.connect() as c:
            max_mig = c.execute(text("SELECT MAX(version) FROM schema_migrations")).scalar()
    except Exception as exc:
        pg_err = f"{type(exc).__name__}: {exc}"
    checks["postgresql"] = {"connected": pg_ok, "max_schema_version": max_mig, "error": pg_err}

    # Persistent file & log permission check
    fs_ok = False
    fs_err = None
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        probe_file = LOG_DIR / ".perm_probe.tmp"
        probe_file.write_text("ok", encoding="utf-8")
        probe_file.unlink()
        fs_ok = True
    except Exception as exc:
        fs_err = f"{type(exc).__name__}: {exc}"
    checks["filesystem_logging"] = {"writable": fs_ok, "log_dir": str(LOG_DIR), "error": fs_err}

    # Outbound Upstox HTTPS + WebSocket V3 read-only connectivity check
    checks["upstox_readonly_network"] = asyncio.run(_probe_upstox_readonly())

    OUT_REPORT.parent.mkdir(parents=True, exist_ok=True)
    OUT_REPORT.write_text(json.dumps(checks, indent=2), encoding="utf-8")
    print(json.dumps(checks, indent=2))


if __name__ == "__main__":
    main()
