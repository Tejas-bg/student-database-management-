"""Apply additive, versioned MySQL migrations.

The runner intentionally accepts only schema additions that can be repeated
safely. It refuses destructive SQL, records applied checksums in a ledger and
never drops, truncates, renames, deletes or updates existing records.

Run from the project root with::

    python backend/scripts/apply_migrations.py --dry-run
    python backend/scripts/apply_migrations.py
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# backend/scripts/apply_migrations.py -> project root is two levels up.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import Config  # noqa: E402

MIGRATIONS_DIR = PROJECT_ROOT / "database" / "migrations"
MIGRATION_RE = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")
FORBIDDEN_START_RE = re.compile(
    r"^(DROP|TRUNCATE|RENAME|DELETE|REPLACE|UPDATE|INSERT)\b", re.IGNORECASE
)

LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    migration_id VARCHAR(20) NOT NULL,
    name VARCHAR(120) NOT NULL,
    checksum CHAR(64) NOT NULL,
    applied_at DATETIME(6) NOT NULL,
    execution_ms INT UNSIGNED NOT NULL DEFAULT 0,
    success TINYINT(1) NOT NULL DEFAULT 1,
    PRIMARY KEY (migration_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")


def strip_comments(sql: str) -> str:
    """Remove SQL comments while preserving statement text."""
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    sql = re.sub(r"--[^\r\n]*", " ", sql)
    return sql


def iter_statements(sql: str) -> list[str]:
    """Split a migration into non-empty statements."""
    return [
        statement.strip()
        for statement in strip_comments(sql).split(";")
        if statement.strip()
    ]


def assert_additive(statement: str) -> None:
    """Reject any statement that could destroy or overwrite existing data."""
    normalized = " ".join(statement.upper().split())
    if FORBIDDEN_START_RE.match(normalized):
        raise ValueError("migration contains forbidden destructive/DML statement: " + normalized[:120])
    if normalized.startswith("CREATE TABLE") and "IF NOT EXISTS" not in normalized:
        raise ValueError("CREATE TABLE must use IF NOT EXISTS: " + normalized[:120])
    if normalized.startswith("CREATE INDEX"):
        return
    if normalized.startswith("ALTER TABLE") and " ADD " not in f" {normalized} ":
        raise ValueError("ALTER TABLE may only ADD objects: " + normalized[:120])
    if not (
        normalized.startswith("CREATE TABLE IF NOT EXISTS")
        or normalized.startswith("CREATE INDEX")
        or normalized.startswith("ALTER TABLE")
    ):
        raise ValueError("unsupported migration statement: " + normalized[:120])


def connect(database: str | None):
    import mysql.connector

    return mysql.connector.connect(
        host=Config.DB_HOST,
        port=Config.DB_PORT,
        user=Config.DB_USER,
        password=Config.DB_PASSWORD,
        database=database or Config.DB_NAME,
        connection_timeout=Config.DB_CONNECT_TIMEOUT,
        charset="utf8mb4",
        autocommit=False,
    )


def _ensure_ledger(connection) -> None:
    cursor = connection.cursor()
    try:
        cursor.execute(LEDGER_DDL)
        connection.commit()
    finally:
        cursor.close()


def _applied_checksums(connection) -> dict[str, str]:
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("SELECT migration_id, checksum FROM schema_migrations")
        return {row["migration_id"]: row["checksum"] for row in cursor.fetchall()}
    finally:
        cursor.close()


def migration_paths(directory: Path = MIGRATIONS_DIR) -> list[Path]:
    paths = []
    for path in sorted(directory.glob("*.sql")):
        if not MIGRATION_RE.match(path.name):
            raise ValueError("invalid migration filename: " + path.name)
        paths.append(path)
    return paths


def apply_migrations(*, database: str | None = None, dry_run: bool = False) -> list[str]:
    results: list[str] = []
    paths = migration_paths()
    if not paths:
        return ["No migrations found."]

    for path in paths:
        sql = path.read_text(encoding="utf-8")
        statements = iter_statements(sql)
        if not statements:
            results.append(f"SKIP {path.name}: empty migration")
            continue
        for statement in statements:
            assert_additive(statement)
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        migration_id = path.name.split("_", 1)[0]
        results.append(f"VALID {path.name}: {len(statements)} additive statement(s), sha256={checksum}")
        if dry_run:
            continue

        connection = connect(database)
        try:
            _ensure_ledger(connection)
            applied = _applied_checksums(connection)
            if migration_id in applied:
                if applied[migration_id] != checksum:
                    raise ValueError(
                        f"{path.name} was already applied with a different checksum; "
                        "add a new migration instead of editing an applied one"
                    )
                results.append(f"SKIP {path.name}: already applied")
                continue
            started = time.perf_counter()
            cursor = connection.cursor()
            try:
                for statement in statements:
                    cursor.execute(statement)
            finally:
                cursor.close()
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    INSERT INTO schema_migrations
                        (migration_id, name, checksum, applied_at, execution_ms, success)
                    VALUES (%s, %s, %s, %s, %s, 1)
                    """,
                    (migration_id, path.name, checksum, _utc_now(), elapsed_ms),
                )
            finally:
                cursor.close()
            connection.commit()
            results.append(f"APPLIED {path.name} in {elapsed_ms} ms")
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply additive database migrations")
    parser.add_argument("--dry-run", action="store_true", help="validate files without connecting to MySQL")
    parser.add_argument("--database", help="target database (defaults to configured DB_NAME)")
    args = parser.parse_args()
    try:
        for line in apply_migrations(database=args.database, dry_run=args.dry_run):
            print(line)
    except Exception as exc:
        print("MIGRATION FAILED:", exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
