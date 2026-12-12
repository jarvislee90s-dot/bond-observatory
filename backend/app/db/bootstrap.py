from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path

from backend.app.db.connection import (
    SCHEMA_VERSION,
    DatabaseCorruptError,
    SchemaVersionMismatchError,
    open_connection,
)
from backend.app.paths import DATABASE_FILENAME, get_data_dir, resolve_resource_path


def _validate(path: Path) -> None:
    connection = open_connection(path, readonly=True)
    try:
        row = connection.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
        if not row or row[0] != str(SCHEMA_VERSION):
            raise SchemaVersionMismatchError("Embedded schema_meta has an incompatible version")
    finally:
        connection.close()


def bootstrap_cold_start(data_dir: Path | None = None) -> Path:
    directory = Path(data_dir).expanduser() if data_dir is not None else get_data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / DATABASE_FILENAME
    calendar = resolve_resource_path("fallback_calendar.json")
    document = json.loads(calendar.read_text(encoding="utf-8"))
    if document.get("version") != "2027-12-31" or set(document.get("markets", {})) != {"IB", "SH", "SZ", "BJ"}:
        raise RuntimeError("Bundled fallback calendar is invalid")
    if target.exists():
        _validate(target)
        return target

    source = resolve_resource_path("golden_observatory.sqlite")
    checksum_path = resolve_resource_path("golden_observatory.sqlite.sha256")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if checksum_path.exists() and digest != checksum_path.read_text().strip().lower():
        raise DatabaseCorruptError("Bundled golden fixture checksum does not match")
    temporary = directory / f"{DATABASE_FILENAME}.tmp"
    temporary.unlink(missing_ok=True)
    try:
        with source.open("rb") as incoming, temporary.open("xb") as outgoing:
            shutil.copyfileobj(incoming, outgoing, length=1024 * 1024)
            outgoing.flush()
            os.fsync(outgoing.fileno())
        _validate(temporary)
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return target
