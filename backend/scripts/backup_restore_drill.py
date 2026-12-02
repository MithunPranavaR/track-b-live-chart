"""Phase 6 Section 9 — Encrypted Backup, Restore & Ledger Reconciliation Drill Utility.

Provides authenticated encryption (PBKDF2-HMAC-SHA256 + CTR-like SHA-256 keystream + Encrypt-then-MAC HMAC-SHA256)
using Python stdlib only (zero new external crypto runtime dependencies), SHA-256 backup manifest checksums,
restore into a clean target database, and exact row-count + financial ledger reconciliation across Phases 1-6.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import struct
import sys
import tempfile
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

MAGIC_HEADER = b"MLAB_ENC_V1\x00"


def _derive_keys(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    material = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, 100_000, dklen=64)
    return material[:32], material[32:]


def _keystream_xor(data: bytes, enc_key: bytes, nonce: bytes) -> bytes:
    out = bytearray(len(data))
    offset = 0
    counter = 0
    while offset < len(data):
        block = hashlib.sha256(enc_key + nonce + struct.pack(">Q", counter)).digest()
        chunk = data[offset : offset + 32]
        for i, b in enumerate(chunk):
            out[offset + i] = b ^ block[i]
        offset += len(chunk)
        counter += 1
    return bytes(out)


def encrypt_bytes(plaintext: bytes, passphrase: str) -> bytes:
    if not passphrase or len(passphrase) < 8:
        raise ValueError("Backup encryption key must be at least 8 characters.")
    salt = os.urandom(16)
    nonce = os.urandom(16)
    enc_key, mac_key = _derive_keys(passphrase, salt)
    ciphertext = _keystream_xor(plaintext, enc_key, nonce)
    mac = hmac.new(mac_key, MAGIC_HEADER + salt + nonce + ciphertext, hashlib.sha256).digest()
    return MAGIC_HEADER + salt + nonce + mac + ciphertext


def decrypt_bytes(blob: bytes, passphrase: str) -> bytes:
    if len(blob) < len(MAGIC_HEADER) + 16 + 16 + 32 or not blob.startswith(MAGIC_HEADER):
        raise ValueError("Invalid encrypted backup header.")
    pos = len(MAGIC_HEADER)
    salt = blob[pos : pos + 16]
    nonce = blob[pos + 16 : pos + 32]
    mac_stored = blob[pos + 32 : pos + 64]
    ciphertext = blob[pos + 64 :]
    enc_key, mac_key = _derive_keys(passphrase, salt)
    mac_expected = hmac.new(mac_key, MAGIC_HEADER + salt + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(mac_stored, mac_expected):
        raise ValueError("Backup integrity verification FAILED (wrong key or tampered archive).")
    return _keystream_xor(ciphertext, enc_key, nonce)


def _snapshot_sqlite_ledger(db_path: Path) -> dict[str, Any]:
    """Capture exact table row counts, schema version, and financial ledger totals for reconciliation."""
    tables = [
        "schema_migrations",
        "platform_daily_runs",
        "stock_screening_results",
        "research_report_snapshots",
        "trading_plan_snapshots",
        "trading_paper_positions",
        "trading_paper_fills",
        "trading_paper_exits",
        "platform_backtest_experiments",
        "platform_audit_events",
    ]
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.cursor()
        existing = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        counts: dict[str, int] = {}
        for t in tables:
            counts[t] = int(cur.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]) if t in existing else -1

        max_schema_ver = (
            int(cur.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0])
            if "schema_migrations" in existing
            else 0
        )
        net_pnl_sum = Decimal("0.00")
        if "trading_paper_positions" in existing:
            for (val,) in cur.execute("SELECT realized_net_pnl_inr FROM trading_paper_positions").fetchall():
                if val is not None:
                    net_pnl_sum += Decimal(str(val))
        return {
            "max_schema_version": max_schema_ver,
            "table_counts": counts,
            "paper_realized_net_pnl_sum_inr": str(net_pnl_sum.quantize(Decimal("0.01"))),
        }
    finally:
        conn.close()


def run_encrypted_backup_restore_drill(
    source_db_path: Path,
    work_dir: Path,
    *,
    passphrase: str,
) -> dict[str, Any]:
    """Perform an end-to-end encrypted backup, tamper detection check, restore, and ledger reconciliation."""
    if not source_db_path.exists():
        raise FileNotFoundError(f"Source database '{source_db_path}' does not exist.")
    work_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    source_summary = _snapshot_sqlite_ledger(source_db_path)

    # 1. Consistent SQLite online backup snapshot -> encrypt -> checksum
    raw_copy = work_dir / "snapshot_raw.db"
    src_conn = sqlite3.connect(str(source_db_path))
    dst_conn = sqlite3.connect(str(raw_copy))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    raw_bytes = raw_copy.read_bytes()
    raw_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    encrypted_blob = encrypt_bytes(raw_bytes, passphrase)
    enc_path = work_dir / "backup_encrypted.mlab"
    enc_path.write_bytes(encrypted_blob)
    enc_sha256 = hashlib.sha256(encrypted_blob).hexdigest()
    raw_copy.unlink(missing_ok=True)  # Remove unencrypted staging file immediately

    # 2. Tamper detection check (verify 1-bit flip is caught by HMAC-SHA256!)
    tampered = bytearray(encrypted_blob)
    tampered[-1] ^= 0xFF
    tamper_rejected = False
    try:
        decrypt_bytes(bytes(tampered), passphrase)
    except ValueError:
        tamper_rejected = True

    # 3. Decrypt & restore to a fresh database path -> verify byte SHA-256 + full ledger reconciliation
    restored_bytes = decrypt_bytes(enc_path.read_bytes(), passphrase)
    restored_sha256 = hashlib.sha256(restored_bytes).hexdigest()
    restored_db = work_dir / "restored_target.db"
    restored_db.write_bytes(restored_bytes)
    restored_summary = _snapshot_sqlite_ledger(restored_db)

    elapsed = round(time.perf_counter() - t0, 4)
    exact_match = (raw_sha256 == restored_sha256) and (source_summary == restored_summary) and tamper_rejected

    return {
        "drill_passed": exact_match,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "source_db": str(source_db_path),
        "encrypted_backup_bytes": len(encrypted_blob),
        "raw_sha256": raw_sha256,
        "encrypted_sha256": enc_sha256,
        "restored_sha256": restored_sha256,
        "tamper_detection_verified": tamper_rejected,
        "source_ledger": source_summary,
        "restored_ledger": restored_summary,
        "elapsed_seconds": elapsed,
        "proposed_rto_hours": 4.0,
        "rto_target_met_in_drill": elapsed < (4.0 * 3600.0),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 6 Encrypted Backup & Restore Reconciliation Drill")
    parser.add_argument("--source-db", default="marketlab.db", help="Path to source SQLite DB")
    parser.add_argument("--self-test", action="store_true", help="Run drill on an ephemeral seeded SQLite DB")
    args = parser.parse_args(argv)

    key = os.getenv("BACKUP_ENCRYPTION_KEY", "phase6_drill_ephemeral_key_2026")
    with tempfile.TemporaryDirectory(prefix="mlab_restore_drill_") as td:
        td_path = Path(td)
        if args.self_test:
            # Create a fresh DB with full schema v1-v10 via SQLAlchemy
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            from sqlalchemy import create_engine
            from app.storage.database import Base, _run_schema_migrations

            src_db = td_path / "self_test_source.db"
            eng = create_engine(f"sqlite:///{src_db}")
            Base.metadata.create_all(eng)
            _run_schema_migrations(eng)
            eng.dispose()
        else:
            src_db = Path(args.source_db)

        report = run_encrypted_backup_restore_drill(src_db, td_path / "work", passphrase=key)
        print(json.dumps(report, indent=2))
        return 0 if report["drill_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
