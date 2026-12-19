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
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal

import openpyxl
from openpyxl import Workbook

from backend.app.db.connection import init_database, open_connection
from backend.app.paths import resolve_resource_path
from backend.app.services import balance_units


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
REQUIRED_FIELDS = {
    "bonds": ("bond_code", "short_name", "issuer", "market"),
    "dm_valuations": ("bond_code", "trade_date"),
    "dm_trades": ("dedup_hash", "bond_code", "trade_date", "trade_time", "channel"),
    "wind_interbank_daily": ("bond_code", "trade_date", "fetch_status"),
    "dm_exchange_daily": ("bond_code", "trade_date"),
    "historical_outstanding": ("bond_code", "trade_date", "outstanding_wan"),
    "market_calendar": ("market", "trade_date", "is_open"),
    "curve_registry": ("curve_id", "family", "tenors_json"),
    "benchmark_curves": ("curve_id", "trade_date", "tenor_years", "yield_pct"),
}
DICTIONARY_SHEET = "字段字典"
# (chinese_table_name, default_source, {col: (chinese_label, unit, note)})
TABLE_DICTIONARY: dict[str, tuple[str, str, dict[str, tuple[str, str, str]]]] = {
    "bonds": ("债券基本要素", "DM / Wind", {
        "bond_code": ("券码", "", "债券代码（含市场后缀，如 .IB / .SH / .SZ）"),
        "short_name": ("简称", "", "债券简称"),
        "issuer": ("发行人", "", "发行主体名称"),
        "market": ("市场", "", "IB 银行间 / SH 上交所 / SZ 深交所 / BJ 北交所"),
        "category": ("类别", "", "债券类别"),
        "bond_type": ("品种", "", "债券品种"),
        "issue_method": ("发行方式", "", "公募 / 私募等"),
        "issue_date": ("发行日", "", "YYYY-MM-DD"),
        "interest_start": ("起息日", "", "YYYY-MM-DD"),
        "first_exercise_date": ("首行权日", "", "YYYY-MM-DD"),
        "maturity_date": ("到期日", "", "YYYY-MM-DD"),
        "issue_size_wan": ("发行规模", "万元", "初始发行面额"),
        "term_structure": ("期限结构", "", "如 3+2"),
        "callable_flag": ("含权标记", "", "1=含权，0=不含权"),
        "perpetual_flag": ("永续标记", "", "1=永续，0=非永续"),
        "cashflow_flag": ("分期还本标记", "", "1=分期还本，0=到期还本"),
        "historical_terms_json": ("历史条款", "", "JSON 文本"),
        "waves_json": ("分期还本计划", "", "JSON 文本"),
        "extra_json": ("附加信息", "", "JSON 文本"),
        "updated_at": ("更新时间", "", "UTC 时间戳"),
    }),
    "dm_valuations": ("DM 每日估值", "DM", {
        "bond_code": ("券码", "", "关联 bonds.bond_code"),
        "trade_date": ("估值日期", "", "YYYY-MM-DD"),
        "clean_price": ("净价", "元", "百元面值净价"),
        "ytm_pct": ("到期收益率", "%", "YTM 口径"),
        "yte_pct": ("行权收益率", "%", "YTE 口径"),
        "tenor_years": ("待偿期", "年", "匹配基准曲线用剩余期限"),
        "tenor_source": ("期限来源", "", "原始记录或日期推算"),
        "valuation_source": ("估值来源", "", "具体估值源标记"),
        "source_json": ("来源明细", "", "逐行原始溯源 JSON"),
        "imported_at": ("入库时间", "", "UTC 时间戳"),
    }),
    "dm_trades": ("DM 逐笔成交", "DM", {
        "dedup_hash": ("去重键", "", "主键，唯一标识一笔成交"),
        "bond_code": ("券码", "", "关联 bonds.bond_code"),
        "trade_date": ("成交日", "", "YYYY-MM-DD"),
        "trade_time": ("成交时刻", "", "HH:MM:SS"),
        "channel": ("渠道", "", "经纪商/交易所渠道"),
        "clean_price": ("净价", "元", "百元面值净价"),
        "ytm_pct": ("到期收益率", "%", "YTM 口径"),
        "yte_pct": ("行权收益率", "%", "YTE 口径"),
        "display_yield_pct": ("显示收益率", "%", "DM 页面展示收益率"),
        "yield_basis": ("收益率口径", "", "YTM / YTE 等"),
        "tenor_years": ("待偿期", "年", "成交日剩余期限"),
        "tenor_source": ("期限来源", "", "原始记录或日期推算"),
        "volume_wan": ("成交面额", "万元", "单笔成交面额"),
        "seq_in_bucket": ("同秒序号", "", "同一秒内排序序号"),
        "price_flag": ("价格标记", "", "净价/收益率异常或特殊标记"),
        "source_json": ("来源明细", "", "逐行原始溯源 JSON"),
        "imported_at": ("入库时间", "", "UTC 时间戳"),
    }),
    "wind_interbank_daily": ("Wind 银行间日量价", "Wind", {
        "bond_code": ("券码", "", "关联 bonds.bond_code"),
        "trade_date": ("日期", "", "YYYY-MM-DD"),
        "fetch_status": ("查询状态", "", "OK=有成交，NO_TRADE=确认无成交"),
        "avg_clean_price": ("日均净价", "元", "NO_TRADE 时必须为空"),
        "face_volume_wan": ("成交面额", "万元", "NO_TRADE 时必须为空"),
        "amount_wan": ("成交金额", "万元", "NO_TRADE 时必须为空"),
        "source_label": ("来源标签", "", "逐行数据来源标记"),
        "source_json": ("来源明细", "", "逐行原始溯源 JSON"),
        "imported_at": ("入库时间", "", "UTC 时间戳"),
    }),
    "dm_exchange_daily": ("DM 交易所日量价", "DM", {
        "bond_code": ("券码", "", "关联 bonds.bond_code"),
        "trade_date": ("日期", "", "YYYY-MM-DD"),
        "avg_clean_price": ("日均净价", "元", "百元面值日均净价"),
        "face_volume_wan": ("成交面额", "万元", "当日成交面额"),
        "amount_wan": ("成交金额", "万元", "当日成交金额"),
        "trade_count": ("成交笔数", "笔", "当日成交笔数"),
        "source_label": ("来源标签", "", "逐行数据来源标记"),
        "source_json": ("来源明细", "", "逐行原始溯源 JSON"),
        "imported_at": ("入库时间", "", "UTC 时间戳"),
    }),
    "historical_outstanding": ("历史存续余额", "DM / Wind", {
        "bond_code": ("券码", "", "关联 bonds.bond_code"),
        "trade_date": ("日期", "", "YYYY-MM-DD"),
        "outstanding_wan": ("存续余额", "万元", "统一单位：万元"),
        "is_approx": ("近似标记", "", "1=近似推算，0=精确值"),
        "source_label": ("来源标签", "", "逐行数据来源标记（区分 DM / Wind / 推算）"),
        "imported_at": ("入库时间", "", "UTC 时间戳"),
    }),
    "market_calendar": ("交易日历", "公共", {
        "market": ("市场", "", "IB / SH / SZ / BJ"),
        "trade_date": ("日期", "", "YYYY-MM-DD"),
        "is_open": ("是否开市", "", "1=交易日，0=休市"),
        "source": ("来源", "", "日历数据来源"),
    }),
    "curve_registry": ("曲线登记", "公共", {
        "curve_id": ("曲线编号", "", "主键"),
        "family": ("曲线族", "", "曲线大类名称"),
        "curve_type": ("曲线类型", "", "收益率曲线类型"),
        "tenors_json": ("期限点列表", "", "JSON 数组（单位：年）"),
        "coverage_end": ("覆盖截止", "", "YYYY-MM-DD"),
        "updated_at": ("更新时间", "", "UTC 时间戳"),
    }),
    "benchmark_curves": ("基准曲线", "中债 / 公共", {
        "curve_id": ("曲线编号", "", "关联 curve_registry.curve_id"),
        "trade_date": ("日期", "", "YYYY-MM-DD"),
        "tenor_years": ("期限", "年", "曲线节点期限"),
        "yield_pct": ("收益率", "%", "基准收益率"),
    }),
}


def _chinese_header(table: str, column: str) -> str:
    meta = TABLE_DICTIONARY.get(table)
    if not meta:
        return column
    entry = meta[2].get(column)
    if not entry:
        return column
    label, unit, _ = entry
    return f"{label}（{unit}）" if unit else label


SHEET_NAME_TO_TABLE: dict[str, str] = {
    meta[0]: table for table, meta in TABLE_DICTIONARY.items()
}


def _export_sheet_name(table: str, chinese_headers: bool) -> str:
    if chinese_headers and table in TABLE_DICTIONARY:
        return TABLE_DICTIONARY[table][0]
    return table
# Workbook sheets may omit whole columns. Only fill *absent* columns that the
# schema declares NOT NULL without a DB-side default; never overwrite cells.
XLSX_COLUMN_DEFAULTS = {
    "bonds": {"updated_at": lambda: _now()},
    "dm_valuations": {"imported_at": lambda: _now()},
    "dm_trades": {"imported_at": lambda: _now()},
    "wind_interbank_daily": {"imported_at": lambda: _now()},
    "dm_exchange_daily": {"imported_at": lambda: _now()},
    "historical_outstanding": {"imported_at": lambda: _now(), "source_label": lambda: "数据包导入"},
    "curve_registry": {"updated_at": lambda: _now()},
}
MARKETS = ("IB", "SH", "SZ", "BJ")
SIZE_LIMITS = {"xlsx": 50 * 1024 * 1024, "sqlite": 500 * 1024 * 1024}
FORMULA = re.compile(r"^[=+\-@\t\r]")
UNESCAPE = re.compile(r"^'(?=[=+\-@\t\r])")
TOKEN = re.compile(r"^[a-f0-9]{64}$")
TTL_SECONDS = 15 * 60
CONFLICT_PREVIEW_LIMIT = 50
LOOKUP_BATCH = 200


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


def _export_unit_version(source: sqlite3.Connection, bond_codes: list[str] | None, include_public: bool) -> str:
    """Determine the package unit version from the exported rows when exporting a selection."""
    if bond_codes is None and include_public:
        return balance_units.detect_unit(source)["version"]
    exported_rows: list[sqlite3.Row] = []
    for query, values in _selected_queries("historical_outstanding", bond_codes, include_public):
        exported_rows.extend(source.execute(query, values).fetchall())
    detected = balance_units.detect_unit_for_rows(exported_rows)
    if detected is not None:
        return detected["version"]
    return balance_units.detect_unit(source)["version"]


def export_package(
    db_path: Path,
    fmt: Format,
    bond_codes: list[str] | None,
    include_public: bool,
    out_path: Path,
    tables: list[str] | None = None,
    chinese_headers: bool = False,
    include_dictionary: bool = False,
) -> Path:
    if fmt not in SIZE_LIMITS:
        raise PackageError("Unsupported package format")
    if tables is not None:
        if not tables:
            raise PackageError("At least one table must be selected for export")
        invalid = [t for t in tables if t not in BUSINESS_TABLES]
        if invalid:
            raise PackageError(f"Unsupported export table(s): {', '.join(invalid)}")
        table_set = set(tables)
        selected_tables = tuple(t for t in TABLE_ORDER if t in table_set)
        effective_public = include_public or any(t in PUBLIC_TABLES for t in selected_tables)
        is_full = bond_codes is None and include_public and len(selected_tables) == len(TABLE_ORDER)
    else:
        selected_tables = TABLE_ORDER
        effective_public = include_public
        is_full = bond_codes is None and include_public
    source = open_connection(Path(db_path), readonly=True)
    output = Path(out_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.unlink(missing_ok=True)
    try:
        export_unit = _export_unit_version(source, bond_codes, effective_public)
        if fmt == "sqlite":
            destination = _prepare_package(temporary)
            mode = "full_snapshot" if is_full else "selection"
            destination.execute("INSERT INTO schema_meta VALUES('package_mode',?,?)", (mode, _now()))
            # Carry the exported rows' unit version (or DB unit version for full snapshots)
            # in the package metadata.
            destination.execute(
                "INSERT INTO schema_meta VALUES(?,?,?)",
                (balance_units.UNIT_KEY, export_unit, _now()),
            )
            for table in selected_tables:
                columns = _columns(source, table)
                insert = f"INSERT INTO {table}({','.join(columns)}) VALUES({','.join('?' for _ in columns)})"
                for query, values in _selected_queries(table, bond_codes, effective_public):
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
            meta_sheet.append(("package_mode", "full_snapshot" if is_full else "selection", _now()))
            meta_sheet.append((balance_units.UNIT_KEY, export_unit, _now()))
            if chinese_headers:
                meta_sheet.append(("header_rows", "2", _now()))
                meta_sheet.append(("header_order", "zh_en", _now()))
            if include_dictionary:
                dict_sheet = workbook.create_sheet(DICTIONARY_SHEET)
                dict_sheet.append(("表英文名", "表中文名", "表默认数据源", "字段英文名", "字段中文名", "单位", "说明 / 口径"))
                for table in selected_tables:
                    t_meta = TABLE_DICTIONARY.get(table, (table, "", {}))
                    for col in _columns(source, table):
                        c_label, c_unit, c_note = t_meta[2].get(col, (col, "", ""))
                        dict_sheet.append((table, t_meta[0], t_meta[1], col, c_label, c_unit, c_note))
            for table in selected_tables:
                columns = _columns(source, table)
                sheet = workbook.create_sheet(_export_sheet_name(table, chinese_headers))
                if chinese_headers:
                    sheet.append(tuple(_chinese_header(table, col) for col in columns))
                    sheet.append(tuple(columns))
                else:
                    sheet.append(tuple(columns))
                count = 0
                for query, values in _selected_queries(table, bond_codes, effective_public):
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
    """Structural validation for a package database.

    Only ``schema_meta`` and ``bonds`` are mandatory. Other business tables may
    be absent; they are reported through ``missing_tables``/``partial`` and
    treated as empty so previews never fail with a 500 just because a producer
    omitted an optional table.
    """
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
        missing = sorted({"schema_meta", "bonds"} - tables)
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


def _table_present(connection: sqlite3.Connection, table: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _present_tables(connection: sqlite3.Connection) -> list[str]:
    """Business tables actually present, in canonical processing order.

    Preview, row validation and commit all use this one derived set so a
    table can never be invisible to preview yet written by commit.
    """
    return [table for table in TABLE_ORDER if _table_present(connection, table)]


def _validate_incoming_rows(connection: sqlite3.Connection, present_tables: list[str]) -> None:
    """Reject malformed rows before any write instead of masking them later."""
    allowed = set(present_tables)
    for table in BUSINESS_TABLES:
        if table not in allowed:
            continue
        required = REQUIRED_FIELDS.get(table, ())
        for index, row in enumerate(connection.execute(f"SELECT * FROM {table}"), start=1):
            values = dict(row)
            absent = [field for field in required if values.get(field) is None or values.get(field) == ""]
            if absent:
                raise PackageError(f"{table} row {index} is missing required field(s): {', '.join(absent)}")
            if table == "bonds" and values.get("market") not in MARKETS:
                raise PackageError(f"bonds row {index} has an invalid market")
            if table == "wind_interbank_daily":
                status = values.get("fetch_status")
                if status not in {"OK", "NO_TRADE"}:
                    raise PackageError(f"wind_interbank_daily row {index} has an invalid fetch_status")
                if status == "NO_TRADE" and any(values.get(field) is not None for field in ("avg_clean_price", "face_volume_wan", "amount_wan")):
                    raise PackageError(f"wind_interbank_daily row {index} violates the NO_TRADE null-value rule")


def _normalize_scalar(value):
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        # Export escapes formula-looking text with a leading apostrophe.
        return UNESCAPE.sub("", value)
    return value


def _normalize_xlsx(path: Path, output: Path) -> None:
    _check_size(path, "xlsx")
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise PackageError("Invalid xlsx workbook") from exc
    allowed_sheets = {"schema_meta", DICTIONARY_SHEET, *BUSINESS_TABLES, *SHEET_NAME_TO_TABLE.keys()}
    raw_names = list(workbook.sheetnames)
    if set(raw_names) - allowed_sheets:
        workbook.close()
        raise PackageError("Workbook sheets are outside the package whitelist")
    sheet_for_table: dict[str, str] = {}
    for raw_name in raw_names:
        if raw_name == DICTIONARY_SHEET:
            continue
        canonical = SHEET_NAME_TO_TABLE.get(raw_name, raw_name)
        sheet_for_table[canonical] = raw_name
    if "bonds" not in sheet_for_table:
        workbook.close()
        raise PackageError("Workbook is missing the bonds sheet")
    destination = _prepare_package(output)
    skip_chinese_row = False
    header_order = ""
    try:
        for table in ("schema_meta", *TABLE_ORDER):
            if table not in sheet_for_table:
                continue
            sheet = workbook[sheet_for_table[table]]
            iterator = sheet.iter_rows(values_only=True)
            try:
                first_row = tuple(next(iterator))
            except StopIteration:
                raise PackageError(f"Empty sheet: {table}")
            expected = _columns(destination, table)
            if table == "schema_meta":
                header = first_row
                indexed = [(position, str(value)) for position, value in enumerate(header) if value is not None]
                columns = [name for _, name in indexed]
                if not columns:
                    raise PackageError(f"Empty header row: {table}")
                if not {"key", "value"} <= set(columns):
                    raise PackageError("schema_meta sheet requires key and value columns")
                if set(columns) - set(expected):
                    raise PackageError("Unexpected columns in schema_meta")
                upsert = (
                    "INSERT INTO schema_meta(key,value,updated_at) VALUES(?,?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at"
                )
                for values in iterator:
                    row = {
                        name: _normalize_scalar(values[position]) if position < len(values) else None
                        for position, name in indexed
                    }
                    if all(value is None for value in row.values()):
                        continue
                    key = row.get("key")
                    if key is None or key == "":
                        raise PackageError("schema_meta row is missing a key")
                    if key == "header_rows" and str(row.get("value", "")).strip() == "2":
                        skip_chinese_row = True
                    if key == "header_order":
                        header_order = str(row.get("value", "")).strip()
                    updated_at = row.get("updated_at")
                    destination.execute(
                        upsert,
                        (key, row.get("value"), updated_at if updated_at not in (None, "") else _now()),
                    )
                continue
            first_cols = [str(value) for value in first_row if value is not None]
            expected_set = set(expected)
            if header_order == "zh_en" or (first_cols and not (set(first_cols) <= expected_set)):
                try:
                    header = tuple(next(iterator))
                except StopIteration:
                    raise PackageError(f"Empty header row: {table}")
                skip_second_row = False
            else:
                header = first_row
                skip_second_row = skip_chinese_row
            indexed = [(position, str(value)) for position, value in enumerate(header) if value is not None]
            columns = [name for _, name in indexed]
            if not columns:
                raise PackageError(f"Empty header row: {table}")
            if set(columns) - set(expected):
                raise PackageError(f"Unexpected columns in {table}")
            absent_columns = [field for field in REQUIRED_FIELDS.get(table, ()) if field not in columns]
            if absent_columns:
                raise PackageError(f"{table} is missing required column(s): {', '.join(absent_columns)}")
            defaults = XLSX_COLUMN_DEFAULTS.get(table, {})
            insert_columns = [column for column in expected if column in columns or column in defaults]
            insert = f"INSERT INTO {table}({','.join(insert_columns)}) VALUES({','.join('?' for _ in insert_columns)})"
            pending = []
            expected_zh = tuple(_chinese_header(table, name) for name in columns)
            first_data_row = True
            for values in iterator:
                if first_data_row:
                    first_data_row = False
                    if skip_second_row:
                        continue
                    candidate = tuple(
                        str(_normalize_scalar(values[position]) or "")
                        if position < len(values) else ""
                        for position, _ in indexed
                    )
                    if candidate == expected_zh:
                        continue
                row = {
                    name: _normalize_scalar(values[position]) if position < len(values) else None
                    for position, name in indexed
                }
                if all(value is None for value in row.values()):
                    continue
                for column, provider in defaults.items():
                    if column not in row:
                        row[column] = provider()
                if any(isinstance(value, float) and not math.isfinite(value) for value in row.values()):
                    raise PackageError(f"Non-finite number in {table}")
                absent = [field for field in REQUIRED_FIELDS.get(table, ()) if row.get(field) is None or row.get(field) == ""]
                if absent:
                    raise PackageError(f"{table} row is missing required field(s): {', '.join(absent)}")
                if table == "bonds" and row.get("market") not in MARKETS:
                    raise PackageError("bonds row has an invalid market")
                if table == "wind_interbank_daily":
                    status = row.get("fetch_status")
                    if status not in {"OK", "NO_TRADE"}:
                        raise PackageError("wind_interbank_daily row has an invalid fetch_status")
                    if status == "NO_TRADE" and any(row.get(field) is not None for field in ("avg_clean_price", "face_volume_wan", "amount_wan")):
                        raise PackageError("wind_interbank_daily row violates the NO_TRADE null-value rule")
                pending.append([row.get(column) for column in insert_columns])
                if len(pending) >= 1000:
                    destination.executemany(insert, pending)
                    pending.clear()
            if pending:
                destination.executemany(insert, pending)
        missing_tables = [table for table in BUSINESS_TABLES if table not in sheet_for_table]
        destination.commit()
        # Physically drop tables whose sheets were absent so the package's
        # real schema (not schema_meta) reports them as missing to preview and
        # commit alike. FK enforcement is disabled for the drops; the rows are
        # already written and the package is reopened read-only later.
        destination.execute("PRAGMA foreign_keys=OFF")
        for table in missing_tables:
            destination.execute(f'DROP TABLE "{table}"')
        destination.execute("DELETE FROM schema_meta WHERE key='missing_tables'")
        destination.execute(
            "INSERT INTO schema_meta(key,value,updated_at) VALUES('missing_tables',?,?)",
            (json.dumps(missing_tables), _now()),
        )
        destination.commit()
        destination.execute("PRAGMA journal_mode=DELETE")
        metadata = {row[0]: row[1] for row in destination.execute("SELECT key,value FROM schema_meta")}
        if metadata.get("package_format") != "bond_observatory_pkg" or metadata.get("schema_version") != "2":
            raise PackageError("Workbook package format or schema version is incompatible")
    except sqlite3.DatabaseError as exc:
        raise PackageError(f"Workbook values violate the v2 schema: {exc}") from exc
    finally:
        workbook.close()
        destination.close()


def _different(local, incoming) -> bool:
    if local is None or incoming is None:
        return local != incoming
    if isinstance(local, (int, float)) and not isinstance(local, bool) and isinstance(incoming, (int, float)) and not isinstance(incoming, bool):
        return not math.isfinite(float(local)) or not math.isfinite(float(incoming)) or abs(float(local) - float(incoming)) > 1e-6
    return local != incoming


def _local_rows_for(local: sqlite3.Connection, table: str, rows: list[sqlite3.Row]) -> dict[tuple, sqlite3.Row]:
    """Bounded primary-key lookups; never materializes an entire local table."""
    keys = PRIMARY_KEYS[table]
    if not rows:
        return {}
    if len(keys) == 1:
        placeholders = ",".join("?" for _ in rows)
        sql = f"SELECT * FROM {table} WHERE {keys[0]} IN ({placeholders})"
        values = [row[keys[0]] for row in rows]
    else:
        selects = " UNION ALL ".join(
            "SELECT " + ",".join("?" for _ in keys) for _ in rows
        )
        sql = f"SELECT * FROM {table} WHERE ({','.join(keys)}) IN ({selects})"
        values = [row[key] for row in rows for key in keys]
    return {tuple(row[key] for key in keys): row for row in local.execute(sql, values)}


def _batches(connection: sqlite3.Connection, table: str, size: int = LOOKUP_BATCH):
    cursor = connection.execute(f"SELECT * FROM {table}")
    while batch := cursor.fetchmany(size):
        yield batch


def _appendable_dm_codes(local: sqlite3.Connection, incoming: sqlite3.Connection, candidates: set[str]) -> set[str]:
    """Bond codes that would receive at least one brand-new DM row.

    ``dm_trades.dedup_hash`` is a global primary key: a trade row attached to a
    new bond can collide with a different local bond. Such a bond must not be
    created as an empty shell with no DM data.
    """
    found: set[str] = set()
    pending = set(candidates)
    if not pending:
        return found
    for table in ("dm_valuations", "dm_trades"):
        if not pending:
            break
        if not _table_present(incoming, table):
            continue
        keys = PRIMARY_KEYS[table]
        for batch in _batches(incoming, table):
            rows = [row for row in batch if row["bond_code"] in pending]
            if not rows:
                continue
            existing = _local_rows_for(local, table, rows)
            for row in rows:
                if tuple(row[key] for key in keys) not in existing:
                    found.add(row["bond_code"])
            pending -= found
    return found


def _row_counter(connection: sqlite3.Connection, table: str, columns: list[str]) -> Counter:
    sql = "SELECT " + ",".join(columns) + f" FROM {table}"
    return Counter(tuple(row) for row in connection.execute(sql))


def _assert_restore_backup(local: sqlite3.Connection, incoming: sqlite3.Connection) -> None:
    """Lossless golden restore gate.

    Only an explicit ``restore_backup=True`` preview may take this path. It
    requires an empty target database and compares every business table
    row-by-row and field-by-field against the built-in golden fixture. The
    package's own metadata is never trusted.
    """
    for table in BUSINESS_TABLES:
        if local.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None:
            raise PackageError("restore_backup 仅允许写入空库")
    golden_path = Path(resolve_resource_path("golden_observatory.sqlite"))
    checksum_path = Path(resolve_resource_path("golden_observatory.sqlite.sha256"))
    if checksum_path.exists():
        expected = checksum_path.read_text(encoding="utf-8").strip().lower()
        actual = hashlib.sha256(golden_path.read_bytes()).hexdigest()
        if actual != expected:
            raise PackageError("内置黄金样本校验失败，拒绝执行完整恢复")
    golden = sqlite3.connect(f"{golden_path.as_uri()}?mode=ro", uri=True)
    try:
        for table in BUSINESS_TABLES:
            golden_columns = _columns(golden, table)
            if _columns(incoming, table) != golden_columns:
                raise PackageError(f"restore_backup 数据包与内置黄金样本不一致：{table} 列结构不同")
            if _row_counter(incoming, table, golden_columns) != _row_counter(golden, table, golden_columns):
                raise PackageError(f"restore_backup 数据包与内置黄金样本不一致：{table} 数据不同")
    finally:
        golden.close()


def _new_bond_decision(local: sqlite3.Connection, incoming: sqlite3.Connection, restore_backup: bool) -> tuple[set[str], dict[str, str]]:
    """Single source of truth for new-bond eligibility.

    Used by both preview and commit so the two phases cannot drift. Returns
    ``(allowed_new_codes, blocked_reasons_by_code)``; existing codes are
    treated as allowed by callers.
    """
    local_codes = {row[0] for row in local.execute("SELECT bond_code FROM bonds")}
    package_bonds: dict[str, sqlite3.Row] = {}
    for row in incoming.execute("SELECT bond_code,short_name,issuer,market FROM bonds"):
        if row["bond_code"]:
            package_bonds[row["bond_code"]] = row
    if restore_backup:
        _assert_restore_backup(local, incoming)
        return {code for code in package_bonds if code not in local_codes}, {}
    dm_counts: Counter = Counter()
    for table in ("dm_valuations", "dm_trades"):
        if not _table_present(incoming, table):
            continue
        for code, count in incoming.execute(f"SELECT bond_code,count(*) FROM {table} GROUP BY bond_code"):
            if code:
                dm_counts[code] += count
    blocked: dict[str, str] = {}
    candidates: set[str] = set()
    for code, bond in package_bonds.items():
        if code in local_codes:
            continue
        missing = [field for field in ("bond_code", "short_name", "issuer", "market") if not bond[field]]
        if bond["market"] not in MARKETS:
            missing.append("valid market")
        # No package_mode/manifest exemption: every locally unknown bond needs
        # at least one DM valuation or trade row.
        if dm_counts.get(code, 0) < 1:
            missing.append("DM 估值或逐笔至少 1 行")
        if missing:
            blocked[code] = "；".join(missing)
        else:
            candidates.add(code)
    with_dm = _appendable_dm_codes(local, incoming, candidates)
    for code in candidates - with_dm:
        blocked[code] = "DM 估值或逐笔的主键全部与本地已有记录冲突（dedup_hash 全局唯一），导入后将没有 DM 数据"
    return with_dm, blocked


def _analyze(local: sqlite3.Connection, incoming: sqlite3.Connection, restore_backup: bool = False) -> dict:
    metadata = {row[0]: row[1] for row in incoming.execute("SELECT key,value FROM schema_meta")}
    package_mode = metadata.get("package_mode", "selection")
    present_tables = _present_tables(incoming)
    missing_tables = [table for table in BUSINESS_TABLES if table not in present_tables]
    # _new_bond_decision performs the restore_backup assertion (single source of truth).
    _validate_incoming_rows(incoming, present_tables)
    local_codes = {row[0] for row in local.execute("SELECT bond_code FROM bonds")}
    package_bonds: dict[str, sqlite3.Row] = {}
    for row in incoming.execute("SELECT bond_code,short_name,issuer,market FROM bonds"):
        if row["bond_code"]:
            package_bonds[row["bond_code"]] = row
    valid_new, blocked_reasons = _new_bond_decision(local, incoming, restore_backup)
    blocked = [
        {"bondCode": code, "reason": blocked_reasons[code]}
        for code in sorted(blocked_reasons)
    ]
    blocked_codes = set(blocked_reasons)
    allowed = (set(package_bonds) | local_codes) - blocked_codes
    appendable_by_table = {table: 0 for table in BUSINESS_TABLES}
    conflicts: list[dict] = []
    for table in present_tables:
        local_columns = _columns(local, table)
        if not local_columns:
            continue
        pk = PRIMARY_KEYS[table]
        for batch in _batches(incoming, table):
            selected: list[sqlite3.Row] = []
            for row in batch:
                if table in BOND_TABLES:
                    code = row["bond_code"]
                    if code in blocked_codes:
                        continue
                    if code not in package_bonds and code not in local_codes:
                        raise PackageError(f"Orphan bond data in {table}: {code}")
                    if code not in allowed:
                        continue
                selected.append(row)
            if not selected:
                continue
            existing_rows = _local_rows_for(local, table, selected)
            for row in selected:
                key = tuple(row[column] for column in pk)
                existing = existing_rows.get(key)
                if existing is None:
                    appendable_by_table[table] += 1
                    continue
                existing_values = dict(existing)
                for column in local_columns:
                    if column in pk:
                        continue
                    local_value = existing_values.get(column)
                    incoming_value = row[column] if column in row.keys() else None
                    if not _different(local_value, incoming_value):
                        continue
                    conflict = {
                        "bondCode": row["bond_code"] if table in BOND_TABLES else None,
                        "table": table,
                        "key": {key_name: row[key_name] for key_name in pk},
                        "field": column,
                        "localValue": local_value,
                        "incomingValue": incoming_value,
                    }
                    if table in BOND_TABLES and table != "bonds" and existing_values.get("bond_code") != row["bond_code"]:
                        conflict["localBondCode"] = existing_values.get("bond_code")
                    conflicts.append(conflict)
    total_conflicts = len(conflicts)
    return {
        "package_mode": package_mode,
        "new_bonds": sorted(valid_new),
        "existing_bonds": sorted(set(package_bonds) & local_codes),
        "blocked_new_bonds": blocked,
        "valid_new_bonds": sorted(valid_new),
        "allowed_bond_codes": sorted(allowed),
        "appendable_count": sum(appendable_by_table.values()),
        "appendable_by_table": appendable_by_table,
        "total_conflicts": total_conflicts,
        "conflicts_preview": conflicts[:CONFLICT_PREVIEW_LIMIT],
        "truncated": total_conflicts > CONFLICT_PREVIEW_LIMIT,
        "missing_tables": missing_tables,
        "partial": bool(missing_tables),
    }


def _cached_package_path(cache: Path, token: str, fmt: str) -> Path:
    """Fixed cache location derived from the token, never from metadata."""
    suffix = "sqlite" if fmt == "sqlite" else "normalized.sqlite"
    return cache / f"{token}.{suffix}"


def _cleanup_expired(cache: Path):
    now = time.time()
    for metadata in cache.glob("*.json"):
        token = metadata.stem
        try:
            document = json.loads(metadata.read_text())
            if document.get("expires_at", 0) >= now:
                continue
            fmt = document.get("format")
            package = Path(document.get("package_path", "")).resolve()
            # Only delete a file at the token-derived cache location; never
            # follow metadata to arbitrary paths.
            if TOKEN.fullmatch(token) and fmt in SIZE_LIMITS:
                expected = _cached_package_path(cache, token, fmt).resolve()
                if package == expected:
                    package.unlink(missing_ok=True)
            metadata.unlink(missing_ok=True)
        except (OSError, ValueError, KeyError):
            metadata.unlink(missing_ok=True)


def preview_package(db_path: Path, upload_path: Path, fmt: Format, restore_backup: bool = False) -> dict:
    """Validate an uploaded package and stage a commit token.

    ``restore_backup=True`` is the only way to import a package without DM
    data (the built-in golden sample): the target must be an empty database
    and the package must match the bundled golden fixture field-for-field, so
    a package cannot exempt itself via metadata. Ordinary previews never pass
    this flag.
    """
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
            result = _analyze(local, incoming, restore_backup=restore_backup)
            incoming_meta = {row[0]: row[1] for row in incoming.execute("SELECT key,value FROM schema_meta")}
            package_unit = incoming_meta.get(balance_units.UNIT_KEY)
            if package_unit not in (balance_units.UNIT_WAN, balance_units.UNIT_LEGACY, balance_units.UNIT_UNKNOWN):
                package_unit = balance_units.detect_unit(incoming)["version"]
            unit_warning = balance_units.unit_warning(package_unit)
        finally:
            local.close()
            incoming.close()
        result = {**result, "unit_version": package_unit, "unit_warning": unit_warning}
        metadata = {
            "package_path": str(cached), "format": fmt, "expires_at": time.time() + TTL_SECONDS,
            "allowed_bond_codes": result["allowed_bond_codes"],
            "blocked_bond_codes": [item["bondCode"] for item in result["blocked_new_bonds"]],
            "total_conflicts": result["total_conflicts"],
            "restore_backup": bool(restore_backup),
            "unit_version": package_unit,
        }
        (cache / f"{token}.json").write_text(json.dumps(metadata), encoding="utf-8")
    except Exception:
        cached.unlink(missing_ok=True)
        (cache / f"{token}.json").unlink(missing_ok=True)
        raise
    return {key: value for key, value in result.items() if key != "allowed_bond_codes"} | {"preview_token": token, "expires_in_seconds": TTL_SECONDS}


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
        fmt = metadata.get("format")
        if TOKEN.fullmatch(token) and fmt in SIZE_LIMITS:
            _cached_package_path(cache, token, fmt).unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        raise PackageError("Preview token has expired; run preview again")
    package = _cached_package_path(cache, token, metadata.get("format", "sqlite")).resolve()
    if not package.is_file():
        raise PackageError("Cached package is unavailable")
    if Path(metadata.get("package_path", "")).resolve() != package:
        raise PackageError("Cached package path is invalid")
    return metadata, path


def _commit_decision(local: sqlite3.Connection, incoming: sqlite3.Connection, restore_backup: bool, preview_blocked: set[str]) -> tuple[set[str], dict[str, str]]:
    """Re-validate eligibility inside the write transaction.

    The package can go stale between preview and commit: local rows may have
    changed. The intersection with ``preview_blocked`` guarantees a bond that
    preview reported as blocked is never committed even if the DB changed in
    a way that would now make it eligible.
    """
    allowed_new, reasons = _new_bond_decision(local, incoming, restore_backup)
    if restore_backup:
        return allowed_new, reasons
    for code in preview_blocked:
        allowed_new.discard(code)
        reasons.setdefault(code, "预览阶段已判定为不可导入")
    return allowed_new, reasons


def commit_package(db_path: Path, preview_token: str) -> dict:
    metadata, token_path = _token_metadata(Path(db_path), preview_token)
    incoming = _validate_sqlite_package(Path(metadata["package_path"]))
    local = open_connection(Path(db_path))
    inserted = {table: 0 for table in BUSINESS_TABLES}
    restore_backup = bool(metadata.get("restore_backup"))
    blocked: dict[str, str] = {}
    try:
        local.execute("PRAGMA foreign_keys=ON")
        local.execute("BEGIN IMMEDIATE")
        # Use the package's actual schema for both validation and the write
        # loop, exactly as preview does; schema_meta is never consulted.
        present_tables = _present_tables(incoming)
        _validate_incoming_rows(incoming, present_tables)
        preview_blocked = set(metadata.get("blocked_bond_codes") or [])
        allowed_new, blocked = _commit_decision(local, incoming, restore_backup, preview_blocked)
        allowed = {row[0] for row in local.execute("SELECT bond_code FROM bonds")} | allowed_new
        local_codes = {row[0] for row in local.execute("SELECT bond_code FROM bonds")}
        package_bonds = {row[0] for row in incoming.execute("SELECT bond_code FROM bonds")}
        package_unit = metadata.get("unit_version")
        local_unit = balance_units.unit_version(local)
        for table in present_tables:
            columns = _columns(incoming, table)
            if not columns:
                continue
            pk = PRIMARY_KEYS[table]
            insert = f"INSERT INTO {table}({','.join(columns)}) VALUES({','.join('?' for _ in columns)})"
            label_idx = columns.index("source_label") if table == "historical_outstanding" and "source_label" in columns else None
            for batch in _batches(incoming, table):
                selected: list[sqlite3.Row] = []
                for row in batch:
                    if table in BOND_TABLES:
                        code = row["bond_code"]
                        if code in blocked:
                            continue
                        if code not in allowed:
                            continue
                        if code not in package_bonds and code not in local_codes:
                            raise PackageError(f"Orphan bond data in {table}: {code}")
                    selected.append(row)
                if not selected:
                    continue
                existing = _local_rows_for(local, table, selected)
                for row in selected:
                    key = tuple(row[column] for column in pk)
                    if key in existing:
                        # Same primary key: reported as a conflict at preview,
                        # never overwritten by commit.
                        continue
                    values = [row[column] for column in columns]
                    if table == "historical_outstanding" and label_idx is not None and not restore_backup:
                        if int(row["is_approx"] or 0) == 0:
                            action = balance_units.classify_row(dict(row))["action"]
                            needs_pending = (
                                action == "pending"
                                or package_unit == balance_units.UNIT_UNKNOWN
                                or (
                                    action == "scale"
                                    and local_unit != balance_units.UNIT_LEGACY
                                    and not (local_unit is None and package_unit == balance_units.UNIT_LEGACY)
                                )
                            )
                            if needs_pending:
                                label = str(values[label_idx] or "").strip()
                                if not label.startswith(balance_units.PENDING_PREFIX):
                                    values[label_idx] = f"{balance_units.PENDING_PREFIX}{label or '未知来源'}"
                    # Plain INSERT: real constraint failures abort the whole
                    # transaction instead of being masked by OR IGNORE.
                    local.execute(insert, values)
                    existing[key] = row
                    inserted[table] += 1
        # Propagate known unit provenance to a database that has none yet.  A package's
        # legacy/unknown rows are never auto-scaled on import; the version is only carried
        # so later exports and queries can see the real unit state.
        if package_unit and balance_units.unit_version(local) is None:
            balance_units.write_meta(local, balance_units.UNIT_KEY, package_unit)
            balance_units.write_meta(local, balance_units.ORIGIN_KEY, "package_import")
        local.commit()
    except sqlite3.IntegrityError as exc:
        local.rollback()
        raise PackageError(f"Package commit rejected atomically: {exc}") from exc
    except Exception:
        local.rollback()
        raise
    finally:
        local.close()
        incoming.close()
    Path(metadata["package_path"]).unlink(missing_ok=True)
    token_path.unlink(missing_ok=True)
    return {
        "status": "ok",
        "inserted_rows": sum(inserted.values()),
        "inserted_by_table": inserted,
        "conflicts_skipped": metadata.get("total_conflicts", 0),
        "blocked_new_bonds": sorted(blocked),
    }
