"""Create a verified logical MySQL backup before schema changes.

The dump is produced with mysqldump in a single transaction and is verified for
size, expected CREATE TABLE statements, INSERT data and the completion marker.
A manifest records the dump SHA-256 and pre-change table/state fingerprints.

Run from the project root with::

    python backend/scripts/backup_database.py --purpose pre_attendance_feedback
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import Config  # noqa: E402

DEFAULT_MYSQLDUMP = Path(r"C:\Program Files\MySQL\MySQL Server 8.4\bin\mysqldump.exe")

EXPECTED_TABLES = (
    "users",
    "students",
    "faculty",
    "attendance_sessions",
    "attendance_records",
    "feedback",
    "schema_migrations",
)

STATE_TABLES = (
    "users",
    "students",
    "faculty",
    "student_enrolments",
    "attendance_sessions",
    "attendance_records",
    "attendance_corrections",
    "attendance_policies",
    "feedback",
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _state_fingerprint(cursor, table: str) -> dict:
    cursor.execute(f"SELECT COUNT(*) AS row_count FROM `{table}`")
    row_count = int(cursor.fetchone()["row_count"])
    cursor.execute(f"SELECT * FROM `{table}` ORDER BY 1")
    rows = cursor.fetchall() or []
    canonical = json.dumps(rows, separators=(",", ":"), sort_keys=True, default=str)
    return {
        "rows": row_count,
        "sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }


def create_backup(purpose: str) -> dict:
    import mysql.connector

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = PROJECT_ROOT / "backup" / f"{purpose}_{stamp}"
    database_dir = backup_dir / "database"
    database_dir.mkdir(parents=True, exist_ok=False)
    dump_path = database_dir / f"{Config.DB_NAME}_full.sql"

    mysqldump = DEFAULT_MYSQLDUMP
    if not mysqldump.is_file():
        raise FileNotFoundError(f"mysqldump not found at {mysqldump}")

    command = [
        str(mysqldump),
        f"--host={Config.DB_HOST}",
        f"--port={Config.DB_PORT}",
        f"--user={Config.DB_USER}",
        "--single-transaction",
        "--routines",
        "--triggers",
        "--hex-blob",
        "--skip-lock-tables",
        "--databases",
        Config.DB_NAME,
    ]
    if Config.DB_PASSWORD:
        command.append(f"--password={Config.DB_PASSWORD}")

    completed = subprocess.run(command, capture_output=True, text=True)
    if completed.returncode != 0:
        raise RuntimeError(f"mysqldump failed: {completed.stderr.strip()[:500]}")
    dump_path.write_text(completed.stdout, encoding="utf-8")

    dump_bytes = dump_path.read_bytes()
    dump_text = dump_bytes.decode("utf-8", errors="replace")
    verification = {
        "dump_nonempty": len(dump_bytes) > 0,
        "completion_marker": "-- Dump completed" in dump_text,
    }
    for table in EXPECTED_TABLES:
        verification[f"create_{table}"] = f"CREATE TABLE `{table}`" in dump_text
    verification["insert_statements"] = "INSERT INTO `" in dump_text
    failed = [name for name, ok in verification.items() if not ok]
    if failed:
        raise RuntimeError("backup verification failed: " + ", ".join(failed))

    connection = mysql.connector.connect(
        host=Config.DB_HOST,
        port=Config.DB_PORT,
        user=Config.DB_USER,
        password=Config.DB_PASSWORD,
        database=Config.DB_NAME,
        charset="utf8mb4",
        autocommit=False,
    )
    try:
        cursor = connection.cursor(dictionary=True)
        try:
            states = {table: _state_fingerprint(cursor, table) for table in STATE_TABLES}
            cursor.execute("SELECT migration_id FROM schema_migrations ORDER BY migration_id")
            ledger = [row["migration_id"] for row in cursor.fetchall()]
        finally:
            cursor.close()
    finally:
        connection.close()

    manifest = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "purpose": purpose,
        "project_root": str(PROJECT_ROOT),
        "backup_directory": str(backup_dir),
        "database_dump": str(dump_path.relative_to(PROJECT_ROOT)).replace("\\", "/"),
        "database_name": Config.DB_NAME,
        "database_host": Config.DB_HOST,
        "database_port": Config.DB_PORT,
        "database_user": Config.DB_USER,
        "database_dump_bytes": len(dump_bytes),
        "database_dump_sha256": _sha256_bytes(dump_bytes),
        "dump_verification": verification,
        "pre_change_state": states,
        "migration_ledger": ledger,
        "note": "Password is intentionally omitted. The dump contains password hashes and must be treated as sensitive.",
    }
    manifest_path = backup_dir / "BACKUP_MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Create and verify a MySQL backup")
    parser.add_argument("--purpose", default="pre_attendance_feedback")
    args = parser.parse_args()
    try:
        manifest = create_backup(args.purpose)
    except Exception as exc:
        print("BACKUP FAILED:", exc, file=sys.stderr)
        return 1
    print(f"BACKUP VERIFIED: {manifest['database_dump']}")
    print(f"SHA-256: {manifest['database_dump_sha256']}")
    print(f"MANIFEST: {manifest['backup_directory']}\\BACKUP_MANIFEST.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
