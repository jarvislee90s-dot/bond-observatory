from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import shutil
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import openpyxl
from openpyxl import Workbook

from backend.app.db.connection import init_database, open_connection
from backend.app.paths import resolve_resource_path


Format = Literal["sqlite", "xlsx"]
BUSINESS_TABLES = ("bonds", "dm_trades", "dm_valuations", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding", "market_calendar", "curve_registry", "benchmark_curves")
BOND_TABLES = BUSINESS_TABLES[:6]
PUBLIC_TABLES = BUSINESS_TABLES[6:]
TABLE_ORDER = ("bonds", "dm_valuations", "dm_trades", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding", "market_calendar", "curve_registry", "benchmark_curves")
PRIMARY_KEYS = {
    "bonds": ("bond_code",), "dm_trades": ("dedup_hash",),
    "dm_valuations": ("bond_code", "trade_date"), "wind_interbank_daily": ("bond_code", "trade_date"),
    "dm_exchange_daily": ("bond_code", "trade_date"), "historical_outstanding": ("bond_code", "trade_date"),
    "market_calendar": ("market", "trade_date"), "curve_registry": ("curve_id",),
    "benchmark_curves": ("curve_id", "trade_date", "tenor_years"),
}
SIZE_LIMITS = {"xlsx": 50 * 1024 * 1024, "sqlite": 500 * 1024 * 1024}
FORMULA = re.compile(r"^[=+\-@\t\r]")
UNESCAPE = re.compile(r"^'(?=[=+\-@\t\r])")
TOKEN = re.compile(r"^[a-f0-9]{64}$")
TTL_SECONDS = 15 * 60


class PackageError(ValueError):
    pass


class PackageTooLargeError(PackageError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _cache(db_path: Path) -> Path:
    path = Path(db_path).resolve().parent / ".package-cache"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        path.chmod(0o700)
    except OSError:
        pass
    return path


def _columns(connection: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in connection.execute(f"PRAGMA table_info({table})")]


def _prepare_package(path: Path) -> sqlite3.Connection:
    path.unlink(missing_ok=True)
    init_database(path)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("DROP TABLE import_plan_items")
    connection.execute("DROP TABLE import_plans")
    connection.execute("DELETE FROM schema_meta")
    connection.executemany("INSERT INTO schema_meta VALUES(?,?,?)", [
        ("package_format", "bond_observatory_pkg", _now()), ("schema_version", "2", _now()),
    ])
    connection.commit()
    return connection


def _selected_queries(table: str, bond_codes: list[str] | None, include_public: bool):
    if table in PUBLIC_TABLES:
        if include_public:
            yield f"SELECT * FROM {table}", []
        return
    if bond_codes is None:
        yield f"SELECT * FROM {table}", []
        return
    if not bond_codes:
        return
    for offset in range(0, len(bond_codes), 500):
        chunk = bond_codes[offset:offset + 500]
        placeholders = ",".join("?" for _ in chunk)
        yield f"SELECT * FROM {table} WHERE bond_code IN ({placeholders})", chunk


def _check_size(path: Path, fmt: str):
    size = path.stat().st_size
    if size > SIZE_LIMITS[fmt]:
        raise PackageTooLargeError(f"{fmt} package exceeds the {SIZE_LIMITS[fmt] // (1024 * 1024)} MB limit")


def export_package(db_path: Path, fmt: Format, bond_codes: list[str] | None, include_public: bool, out_path: Path) -> Path:
    if fmt not in SIZE_LIMITS:
        raise PackageError("Unsupported package format")
    source = open_connection(Path(db_path), readonly=True)
    output = Path(out_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.unlink(missing_ok=True)
    try:
        if fmt == "sqlite":
            destination = _prepare_package(temporary)
            mode = "full_snapshot" if bond_codes is None and include_public else "selection"
            destination.execute("INSERT INTO schema_meta VALUES('package_mode',?,?)", (mode, _now()))
            for table in TABLE_ORDER:
                columns = _columns(source, table)
                insert = f"INSERT INTO {table}({','.join(columns)}) VALUES({','.join('?' for _ in columns)})"
                for query, values in _selected_queries(table, bond_codes, include_public):
                    cursor = source.execute(query, values)
                    while batch := cursor.fetchmany(1000):
                        destination.executemany(insert, [tuple(row) for row in batch])
            destination.commit()
            destination.execute("PRAGMA journal_mode=DELETE")
            destination.execute("VACUUM")
            destination.close()
        else:
            workbook = Workbook(write_only=True)
            meta_sheet = workbook.create_sheet("schema_meta")
            meta_sheet.append(("key", "value", "updated_at"))
            meta_sheet.append(("package_format", "bond_observatory_pkg", _now()))
            meta_sheet.append(("schema_version", "2", _now()))
            meta_sheet.append(("package_mode", "full_snapshot" if bond_codes is None and include_public else "selection", _now()))
            for table in TABLE_ORDER:
                columns = _columns(source, table)
                sheet = workbook.create_sheet(table)
                sheet.append(tuple(columns))
                count = 0
                for query, values in _selected_queries(table, bond_codes, include_public):
                    cursor = source.execute(query, values)
                    for row in cursor:
                        count += 1
                        if count > 1_048_575:
                            raise PackageError(f"{table} exceeds the Excel sheet row limit; use sqlite format")
                        escaped = []
                        for value in row:
                            if isinstance(value, float) and not math.isfinite(value):
                                raise PackageError(f"Non-finite value in {table}")
                            if isinstance(value, str) and FORMULA.match(value):
                                value = "'" + value
                            escaped.append(value)
                        sheet.append(tuple(escaped))
            workbook.save(temporary)
        os.replace(temporary, output)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    finally:
        source.close()
    return output


def _validate_sqlite_package(path: Path) -> sqlite3.Connection:
    _check_size(path, "sqlite")
    with path.open("rb") as stream:
        if stream.read(16) != b"SQLite format 3\x00":
            raise PackageError("Invalid SQLite magic header")
    connection = None
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise PackageError("Package quick_check failed")
        if connection.execute("PRAGMA user_version").fetchone()[0] != 2:
            raise PackageError("Unsupported package schema version")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {"schema_meta", *BUSINESS_TABLES}
        missing = sorted(required - tables)
        if missing:
            raise PackageError("Package is missing required tables: " + ", ".join(missing))
        if tables & {"import_plans", "import_plan_items"}:
            raise PackageError("Runtime task tables are not allowed in a business package")
        if not tables <= {"schema_meta", *BUSINESS_TABLES}:
            raise PackageError("Package contains tables outside the business whitelist")
        metadata = {row[0]: row[1] for row in connection.execute("SELECT key,value FROM schema_meta")}
        if metadata.get("package_format") != "bond_observatory_pkg" or metadata.get("schema_version") != "2":
            raise PackageError("Package format or schema_version is incompatible")
        schema = sqlite3.connect(":memory:")
        schema.executescript(resolve_resource_path("schema.sql").read_text(encoding="utf-8"))
        try:
            for table in BUSINESS_TABLES:
                if table in tables and _columns(connection, table) != _columns(schema, table):
                    raise PackageError(f"Invalid columns in {table}")
        finally:
            schema.close()
        return connection
    except PackageError:
        if connection is not None:
            connection.close()
        raise
    except sqlite3.DatabaseError as exc:
        if connection is not None:
            connection.close()
        raise PackageError("Invalid or corrupt SQLite package") from exc


def _normalize_xlsx(path: Path, output: Path) -> None:
    _check_size(path, "xlsx")
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise PackageError("Invalid xlsx workbook") from exc
    allowed_sheets = {"schema_meta", *BUSINESS_TABLES}
    required_sheets = {"schema_meta", *BUSINESS_TABLES}
    missing_sheets = sorted(required_sheets - set(workbook.sheetnames))
    if set(workbook.sheetnames) - allowed_sheets or missing_sheets:
        workbook.close()
        if missing_sheets:
            raise PackageError("Workbook is missing required sheets: " + ", ".join(missing_sheets))
        raise PackageError("Workbook sheets are outside the package whitelist")
    destination = _prepare_package(output)
    try:
        for table in ("schema_meta", *TABLE_ORDER):
            if table not in workbook.sheetnames:
                continue
            sheet = workbook[table]
            iterator = sheet.iter_rows(values_only=True)
            try:
                headers = tuple(next(iterator))
            except StopIteration:
                raise PackageError(f"Empty sheet: {table}")
            expected = _columns(destination, table)
            if list(headers) != expected:
                raise PackageError(f"Unexpected columns in {table}; expected the exported template")
            insert = f"INSERT OR IGNORE INTO {table}({','.join(expected)}) VALUES({','.join('?' for _ in expected)})"
            batch = []
            for values in iterator:
                row = [UNESCAPE.sub("", value) if isinstance(value, str) else value for value in values]
                if all(value is None for value in row):
                    continue
                if any(isinstance(value, float) and not math.isfinite(value) for value in row):
                    raise PackageError(f"Non-finite number in {table}")
                batch.append(row)
                if len(batch) >= 1000:
                    destination.executemany(insert, batch)
                    batch.clear()
            if batch:
                destination.executemany(insert, batch)
        destination.commit()
        metadata = {row[0]: row[1] for row in destination.execute("SELECT key,value FROM schema_meta")}
        if metadata.get("package_format") != "bond_observatory_pkg" or metadata.get("schema_version") != "2":
            raise PackageError("Workbook package format or schema version is incompatible")
    except sqlite3.DatabaseError as exc:
        raise PackageError("Workbook values violate the v2 schema") from exc
    finally:
        workbook.close()
        destination.close()


def _local_row(local: sqlite3.Connection, table: str, incoming: sqlite3.Row) -> sqlite3.Row | None:
    keys = PRIMARY_KEYS[table]
    where = " AND ".join(f"{key} IS ?" for key in keys)
    return local.execute(f"SELECT * FROM {table} WHERE {where}", [incoming[key] for key in keys]).fetchone()


def _different(local, incoming) -> bool:
    if local is None or incoming is None:
        return local != incoming
    if isinstance(local, (int, float)) and not isinstance(local, bool) and isinstance(incoming, (int, float)) and not isinstance(incoming, bool):
        return not math.isfinite(float(local)) or not math.isfinite(float(incoming)) or abs(float(local) - float(incoming)) > 1e-6
    return local != incoming


def _analyze(local: sqlite3.Connection, incoming: sqlite3.Connection) -> dict:
    package_bonds = {row["bond_code"]: row for row in incoming.execute("SELECT * FROM bonds")}
    mode_row = incoming.execute("SELECT value FROM schema_meta WHERE key='package_mode'").fetchone()
    package_mode = mode_row[0] if mode_row else "selection"
    local_codes = {row[0] for row in local.execute("SELECT bond_code FROM bonds")}
    blocked, valid_new = [], []
    for code, row in package_bonds.items():
        if code in local_codes:
            continue
        missing = [field for field in ("bond_code", "short_name", "issuer", "market") if not row[field]]
        if row["market"] not in ("IB", "SH", "SZ", "BJ"):
            missing.append("valid market")
        dm_count = incoming.execute("SELECT count(*) FROM dm_valuations WHERE bond_code=?", (code,)).fetchone()[0]
        dm_count += incoming.execute("SELECT count(*) FROM dm_trades WHERE bond_code=?", (code,)).fetchone()[0]
        if dm_count < 1:
            missing.append("DM 估值或逐笔至少 1 行")
        if missing:
            blocked.append({"bondCode": code, "reason": "；".join(missing)})
        else:
            valid_new.append(code)
    blocked_codes = {item["bondCode"] for item in blocked}
    allowed = (set(package_bonds) | local_codes) - blocked_codes
    conflicts, appendable = [], {table: 0 for table in BUSINESS_TABLES}
    for table in TABLE_ORDER:
        columns = _columns(incoming, table)
        if not columns:
            continue
        for row in incoming.execute(f"SELECT * FROM {table}"):
            code = row["bond_code"] if table in BOND_TABLES else None
            if code and code not in package_bonds and code not in local_codes:
                raise PackageError(f"Orphan bond data in {table}: {code}")
            if code and code not in allowed:
                continue
            existing = _local_row(local, table, row)
            if existing is None:
                appendable[table] += 1
                continue
            for column in columns:
                if _different(existing[column], row[column]):
                    conflicts.append({
                        "bondCode": code, "table": table,
                        "key": {key: row[key] for key in PRIMARY_KEYS[table]},
                        "field": column, "localValue": existing[column], "incomingValue": row[column],
                    })
    return {
        "package_mode": package_mode,
        "new_bonds": sorted(valid_new), "existing_bonds": sorted(set(package_bonds) & local_codes),
        "blocked_new_bonds": blocked, "allowed_bond_codes": sorted(allowed),
        "appendable_count": sum(appendable.values()), "appendable_by_table": appendable,
        "total_conflicts": len(conflicts), "conflicts_preview": conflicts[:50], "truncated": len(conflicts) > 50,
    }


def _cleanup_expired(cache: Path):
    now = time.time()
    for metadata in cache.glob("*.json"):
        try:
            document = json.loads(metadata.read_text())
            if document.get("expires_at", 0) < now:
                Path(document["package_path"]).unlink(missing_ok=True)
                metadata.unlink(missing_ok=True)
        except (OSError, ValueError, KeyError):
            metadata.unlink(missing_ok=True)


def preview_package(db_path: Path, upload_path: Path, fmt: Format) -> dict:
    if fmt not in SIZE_LIMITS:
        raise PackageError("Unsupported package format")
    upload = Path(upload_path).resolve()
    _check_size(upload, fmt)
    cache = _cache(Path(db_path))
    _cleanup_expired(cache)
    token = secrets.token_hex(32)
    cached = cache / f"{token}.{fmt if fmt == 'sqlite' else 'normalized.sqlite'}"
    try:
        if fmt == "sqlite":
            shutil.copy2(upload, cached)
            cached.chmod(0o600)
        else:
            _normalize_xlsx(upload, cached)
            cached.chmod(0o600)
        incoming = _validate_sqlite_package(cached)
        local = open_connection(Path(db_path), readonly=True)
        try:
            result = _analyze(local, incoming)
        finally:
            local.close()
            incoming.close()
        metadata = {
            "package_path": str(cached), "expires_at": time.time() + TTL_SECONDS,
            "allowed_bond_codes": result["allowed_bond_codes"], "total_conflicts": result["total_conflicts"],
        }
        (cache / f"{token}.json").write_text(json.dumps(metadata), encoding="utf-8")
        return {key: value for key, value in result.items() if key != "allowed_bond_codes"} | {"preview_token": token, "expires_in_seconds": TTL_SECONDS}
    except Exception:
        cached.unlink(missing_ok=True)
        (cache / f"{token}.json").unlink(missing_ok=True)
        raise


def _token_metadata(db_path: Path, token: str) -> tuple[dict, Path]:
    if not TOKEN.fullmatch(token):
        raise PackageError("Invalid preview token")
    cache = _cache(Path(db_path))
    path = cache / f"{token}.json"
    try:
        metadata = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PackageError("Preview token does not exist") from exc
    if metadata.get("expires_at", 0) < time.time():
        Path(metadata.get("package_path", "")).unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        raise PackageError("Preview token has expired; run preview again")
    package = Path(metadata["package_path"]).resolve()
    if package.parent != cache.resolve() or not package.is_file():
        raise PackageError("Cached package is unavailable")
    return metadata, path


def commit_package(db_path: Path, preview_token: str) -> dict:
    metadata, token_path = _token_metadata(Path(db_path), preview_token)
    incoming = _validate_sqlite_package(Path(metadata["package_path"]))
    local = open_connection(Path(db_path))
    allowed = set(metadata["allowed_bond_codes"])
    inserted = {table: 0 for table in BUSINESS_TABLES}
    try:
        local.execute("PRAGMA foreign_keys=ON")
        local.execute("BEGIN IMMEDIATE")
        for table in TABLE_ORDER:
            columns = _columns(incoming, table)
            if not columns:
                continue
            sql = f"INSERT OR IGNORE INTO {table}({','.join(columns)}) VALUES({','.join('?' for _ in columns)})"
            batch = []
            for row in incoming.execute(f"SELECT * FROM {table}"):
                if table in BOND_TABLES and row["bond_code"] not in allowed:
                    continue
                batch.append(tuple(row[column] for column in columns))
                if len(batch) >= 1000:
                    before = local.total_changes
                    local.executemany(sql, batch)
                    inserted[table] += local.total_changes - before
                    batch.clear()
            if batch:
                before = local.total_changes
                local.executemany(sql, batch)
                inserted[table] += local.total_changes - before
        local.commit()
    except Exception:
        local.rollback()
        raise
    finally:
        local.close()
        incoming.close()
    Path(metadata["package_path"]).unlink(missing_ok=True)
    token_path.unlink(missing_ok=True)
    return {"status": "ok", "inserted_rows": sum(inserted.values()), "inserted_by_table": inserted, "conflicts_skipped": metadata["total_conflicts"]}
