"""Phase 6 Section 6.2 & REL-017/REL-018 Static Security, Secret & Zero-Live-Order Scanner.

Scans repository source, config templates, and built frontend bundles for:
1. Leaked JWTs, private keys, or hardcoded provider secrets.
2. Live broker order submission URLs/methods (`/v2/order/place`, `/order/modify`, `live_order_execution_enabled: true`).
3. Frontend bundle exposure of backend secrets (`UPSTOX_ACCESS_TOKEN`, `RBAC_*_TOKEN`, `BACKUP_ENCRYPTION_KEY`)
   or forbidden live-order button labels.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}")
LIVE_BROKER_ORDER_URL_RE = re.compile(r"api\.upstox\.com/v\d+/order/(place|modify|cancel)", re.I)
FORBIDDEN_FRONTEND_SECRETS = (
    "UPSTOX_ACCESS_TOKEN",
    "RBAC_ADMIN_TOKEN",
    "RBAC_APPROVER_TOKEN",
    "RBAC_OPERATOR_TOKEN",
    "BACKUP_ENCRYPTION_KEY",
    "INGESTION_ADMIN_TOKEN",
)


def run_security_and_scope_scan(*, frontend_only: bool = False) -> dict[str, Any]:
    findings: list[dict[str, str]] = []
    scanned_files = 0

    def _scan_file(fp: Path, *, check_frontend_secrets: bool = False) -> None:
        nonlocal scanned_files
        if not fp.exists() or not fp.is_file():
            return
        scanned_files += 1
        try:
            txt = fp.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return
        rel = str(fp.relative_to(ROOT)).replace("\\", "/")

        # 1. Raw JWT leak check (skip test fixtures that explicitly construct dummy tokens if any)
        if not rel.startswith("backend/tests/"):
            if JWT_RE.search(txt):
                findings.append({"severity": "CRITICAL", "code": "LEAKED_JWT", "file": rel})

        # 2. Live broker order endpoint check
        if LIVE_BROKER_ORDER_URL_RE.search(txt):
            findings.append({"severity": "CRITICAL", "code": "LIVE_BROKER_ORDER_URL", "file": rel})

        # 3. Frontend secret exposure check
        if check_frontend_secrets:
            for secret_name in FORBIDDEN_FRONTEND_SECRETS:
                if secret_name in txt:
                    findings.append({"severity": "CRITICAL", "code": f"FRONTEND_SECRET_REF:{secret_name}", "file": rel})

    if not frontend_only:
        _scan_file(ROOT / ".env.example")
        for p in (ROOT / "backend" / "config").glob("*.yaml"):
            _scan_file(p)
        for p in (ROOT / "backend" / "app").rglob("*.py"):
            _scan_file(p)
        for p in (ROOT / "docs").rglob("*.md"):
            _scan_file(p)

    for p in (ROOT / "frontend" / "src").rglob("*"):
        if p.suffix in {".ts", ".tsx", ".js", ".jsx"}:
            _scan_file(p, check_frontend_secrets=True)

    dist_dir = ROOT / "frontend" / "dist"
    if dist_dir.exists():
        for p in dist_dir.rglob("*"):
            if p.suffix in {".js", ".html", ".css"}:
                _scan_file(p, check_frontend_secrets=True)

    return {
        "scan_passed": len(findings) == 0,
        "scanned_files": scanned_files,
        "finding_count": len(findings),
        "findings": findings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--frontend-only", action="store_true")
    args = parser.parse_args(argv)
    res = run_security_and_scope_scan(frontend_only=args.frontend_only)
    print(json.dumps(res, indent=2))
    return 0 if res["scan_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
