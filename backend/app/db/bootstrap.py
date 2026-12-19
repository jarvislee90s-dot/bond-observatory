from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from backend.app.db.connection import (
    SCHEMA_VERSION,
    DatabaseCorruptError,
    SchemaVersionMismatchError,
    open_connection,
)
from backend.app.paths import DATABASE_FILENAME, get_data_dir, resolve_resource_path
from backend.app.services import balance_units


# Two-phase cold start: ``bootstrap_cold_start`` copies the bundled fixture
# byte-for-byte (so the original cold-start digest assertion stays valid and
# the shipped fixture's published sha256 is never touched), while ``create_app``
# enables WAL when the work database is actually opened.  The fixture itself is
# opened read-only and is never written or switched to WAL.
_TEMP_SUFFIX = ".tmp"
_VALIDATION_ATTEMPTS = 4
_VALIDATION_DELAY = 0.1


def _validate(path: Path, *, readonly: bool = True) -> None:
    """Validate schema compatibility of a regular or temporary database file.

    The existing user database is validated read-write so SQLite can recover a
    hot journal/WAL left behind by a crashed process; the bundled fixture and
    freshly copied temporary files are only ever opened read-only.
    """
    connection = open_connection(path, readonly=readonly)
    try:
        row = connection.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
        if not row or row[0] != str(SCHEMA_VERSION):
            raise SchemaVersionMismatchError("Embedded schema_meta has an incompatible version")
    finally:
        connection.close()


def _validate_published(target: Path) -> None:
    """Validate a work database published by this or another process.

    A cooperating process only publishes fully written and fsynced files, so a
    failure here means the file is genuinely invalid.  A short retry absorbs
    the tiny window where a non-cooperating creator is still copying.
    """
    last_error: Exception | None = None
    for attempt in range(_VALIDATION_ATTEMPTS):
        try:
            _validate(target, readonly=False)
            return
        except (DatabaseCorruptError, SchemaVersionMismatchError) as exc:
            last_error = exc
            if attempt + 1 < _VALIDATION_ATTEMPTS:
                time.sleep(_VALIDATION_DELAY)
    assert last_error is not None
    raise last_error


def _fsync_directory(directory: Path) -> None:
    """Best-effort directory fsync so a published name survives a crash."""
    if os.name == "nt":
        return
    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _publish(temporary: Path, target: Path) -> bool:
    """Atomically publish ``temporary`` as ``target`` without clobbering it.

    Exactly one contender can create the target name; the others observe the
    already-published file and never overwrite it.  On Windows ``os.rename``
    is a non-overwriting move, on POSIX a hard link is the only portable
    no-clobber primitive.  There is deliberately no "check then replace"
    fallback: that pattern is racy and could destroy a user database created
    between the check and the rename.  Filesystems without hard-link support
    fail loudly instead of risking data loss.
    """
    if os.name == "nt":
        try:
            os.rename(temporary, target)
        except FileExistsError:
            return False
    else:
        try:
            os.link(temporary, target)
        except FileExistsError:
            return False
        except OSError as exc:
            raise RuntimeError(
                "Cannot atomically publish the cold-start database on this filesystem: "
                "hard links are required so an existing user database can never be overwritten"
            ) from exc
        else:
            temporary.unlink(missing_ok=True)
    _fsync_directory(target.parent)
    return True


def bootstrap_cold_start(data_dir: Path | None = None) -> Path:
    """Create the user work database from the bundled golden fixture once.

    Concurrent first starts (multiple threads or processes on one fresh data
    directory) are supported: each contender copies the fixture to a uniquely
    named temporary file, validates it, and atomically publishes it.  Exactly
    one copy wins; every caller returns the same valid work database and no
    contender ever overwrites an existing user database.  The bundled golden
    fixture is opened read-only and is never written.

    The published copy is byte-identical to the fixture, preserving the
    original cold-start digest contract.  WAL is enabled later by
    :func:`backend.app.main.create_app` when the work database is opened, so
    runtime WAL sidecars never affect the shipped sample or a concurrent
    contender's digest comparison.
    """
    directory = Path(data_dir).expanduser() if data_dir is not None else get_data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / DATABASE_FILENAME
    calendar = resolve_resource_path("fallback_calendar.json")
    document = json.loads(calendar.read_text(encoding="utf-8"))
    if document.get("version") != "2027-12-31" or set(document.get("markets", {})) != {"IB", "SH", "SZ", "BJ"}:
        raise RuntimeError("Bundled fallback calendar is invalid")
    if target.exists():
        _validate_published(target)
        return target

    source = resolve_resource_path("golden_observatory.sqlite")
    checksum_path = resolve_resource_path("golden_observatory.sqlite.sha256")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if checksum_path.exists() and digest != checksum_path.read_text().strip().lower():
        raise DatabaseCorruptError("Bundled golden fixture checksum does not match")

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f"{DATABASE_FILENAME}.", suffix=_TEMP_SUFFIX, dir=directory
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as outgoing, source.open("rb") as incoming:
            shutil.copyfileobj(incoming, outgoing, length=1024 * 1024)
            outgoing.flush()
            os.fsync(outgoing.fileno())
        _validate(temporary, readonly=True)
        if not _publish(temporary, target):
            # Another contender published first; its file was complete before
            # the link became visible, so validate and share it.
            _validate_published(target)
        # The newly published file is a byte-identical frozen-sample copy.  Record
        # provenance next to it so the first application open can apply the versioned
        # unit conversion once; pre-existing user databases never get this marker.
        balance_units.write_cold_start_provenance(target, digest)
    finally:
        temporary.unlink(missing_ok=True)
    return target
