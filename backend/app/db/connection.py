from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from backend.app.paths import resolve_resource_path


SCHEMA_VERSION = 2


class DatabaseCorruptError(RuntimeError):
    pass


class SchemaVersionMismatchError(RuntimeError):
    pass


def init_database(db_path: Path) -> None:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.executescript(resolve_resource_path("schema.sql").read_text(encoding="utf-8"))
        connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        connection.execute(
            "INSERT INTO schema_meta(key,value,updated_at) VALUES('schema_version',?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
            (str(SCHEMA_VERSION), timestamp),
        )
        connection.commit()
    finally:
        connection.close()


def open_connection(db_path: Path, readonly: bool = False, verify: bool = True) -> sqlite3.Connection:
    path = Path(db_path).expanduser().resolve()
    try:
        if readonly:
            connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5, check_same_thread=False)
        else:
            connection = sqlite3.connect(path, timeout=5, check_same_thread=False)
    except sqlite3.DatabaseError as exc:
        raise DatabaseCorruptError(f"Cannot open SQLite database: {path}") from exc
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA foreign_keys=ON")
        if not readonly:
            connection.execute("PRAGMA synchronous=NORMAL")
        if verify:
            result = connection.execute("PRAGMA quick_check").fetchone()
            if not result or result[0] != "ok":
                raise DatabaseCorruptError(f"SQLite quick_check failed: {result[0] if result else 'no result'}")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                raise SchemaVersionMismatchError(f"Expected schema v{SCHEMA_VERSION}, found v{version}")
        if verify and not readonly:
            meta = connection.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
            if not meta or meta[0] != str(SCHEMA_VERSION):
                raise SchemaVersionMismatchError("schema_meta schema_version is missing or incompatible")
        return connection
    except (DatabaseCorruptError, SchemaVersionMismatchError):
        connection.close()
        raise
    except sqlite3.DatabaseError as exc:
        connection.close()
        raise DatabaseCorruptError(f"Invalid or corrupt SQLite database: {path}") from exc
