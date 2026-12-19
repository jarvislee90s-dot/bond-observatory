"""Wind gap template: download / validate / commit for the two Wind-only tables.

The rule that matters most (frozen invariant 7): a template may only fill
``wind_interbank_daily`` and ``historical_outstanding`` for bonds that already exist
locally. **One** unknown code blocks the entire file — no orphan rows, no fabricated master
records — and the response lists every unknown code so the user can fix the file.

Commit semantics:
  * an existing exact balance and an existing OK/NO_TRADE row are never overwritten;
  * ``is_approx=1`` is upgraded to ``is_approx=0`` from a template exact row;
  * the token is single-use, bound to this database file and expires (15 min);
  * every bond is re-checked inside the write transaction, so deleting a bond between
    preview and commit refuses the commit instead of leaving orphans.
"""
from __future__ import annotations

import csv
import io
import math
import re
import secrets
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal

import openpyxl
from openpyxl import Workbook

TABLE_COLUMNS = {
    "wind_interbank_daily": ("bond_code", "trade_date", "fetch_status", "avg_clean_price",
                             "face_volume_wan", "amount_wan"),
    "historical_outstanding": ("bond_code", "trade_date", "outstanding_wan"),
}
TABLES = tuple(TABLE_COLUMNS)
STATUSES = ("OK", "NO_TRADE")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
BOND_CODE = re.compile(r"^[A-Za-z0-9]+\.(IB|SH|SZ|BJ)$")
MAX_ROWS = 200_000
TTL_SECONDS = 15 * 60
MAX_COLUMNS = 16
MAX_SHEET_ROWS = 200_001
MAX_SHEETS = 4
MAX_CSV_BYTES = 20 * 1024 * 1024
#: Inflated XLSX safety envelope (checked from the ZIP directory before openpyxl).
MAX_XLSX_INFLATED_BYTES = 64 * 1024 * 1024
MAX_XLSX_MEMBER_BYTES = 32 * 1024 * 1024
TEMPLATE_NOTE_SECOND = (
    "wind_interbank_daily 仅支持银行间债券（.IB）的日量价；historical_outstanding 可包含交易所债券的精确存量。"
)

_TEMPLATE_NOTE = (
    "Wind 缺口补数模板。仅允许本地已收录债券，仅可写 wind_interbank_daily 与 "
    "historical_outstanding 两张表。fetch_status 只能是 OK 或 NO_TRADE；NO_TRADE 行的"
    "三个数值列必须留空；OK 行的均价、面值面额与成交金额三项必须全部为正数并满足价额量一致性；"
    "模板不允许新增未知券、覆盖已确认记录或用推算值冒充源值。"
    "任何一行出现本地不存在的债券代码，整包都会被拒绝。"
    "wind_interbank_daily 仅支持银行间债券（.IB）；historical_outstanding 可包含交易所债券的精确存量。"
)


class WindTemplateError(ValueError):
    pass


class WindTemplateUnknownBonds(WindTemplateError):
    def __init__(self, message: str, codes: list[str]):
        super().__init__(message)
        self.codes = codes


# ------------------------------------------------------------------ template
def generate_template(fmt: Literal["xlsx", "csv"]) -> bytes:
    """A blank template with a header and one example comment row outside the data range."""
    if fmt not in ("xlsx", "csv"):
        raise WindTemplateError("format must be xlsx or csv")
    header = ["table", "bond_code", "trade_date", "fetch_status", "avg_clean_price",
              "face_volume_wan", "amount_wan", "outstanding_wan"]
    if fmt == "csv":
        buffer = io.StringIO()
        buffer.write("﻿")
        writer = csv.writer(buffer)
        writer.writerow(header)
        # An explanatory line, not a data row: a leading "#" makes the parser skip it.
        writer.writerow(["# " + _TEMPLATE_NOTE])
        writer.writerow(["# " + TEMPLATE_NOTE_SECOND])
        return buffer.getvalue().encode("utf-16" if False else "utf-8")
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "wind_gap"
    sheet.append(header)
    # The leading "#" is what the parser uses to skip this line; keep both formats equal.
    sheet.append(["# " + _TEMPLATE_NOTE])
    sheet.append(["# " + TEMPLATE_NOTE_SECOND])
    notes = workbook.create_sheet("说明")
    notes.append(["表", "允许写入的列"])
    for table, columns in TABLE_COLUMNS.items():
        notes.append([table, ", ".join(columns[1:])])
    notes.append([])
    notes.append([_TEMPLATE_NOTE])
    notes.append([TEMPLATE_NOTE_SECOND])
    notes.append(["量价三列与 outstanding_wan 均按万元填写；三列分别为均价(元)、成交面额(万元)、成交金额(万元)。"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------- validation
def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def _is_blank_row(values: list) -> bool:
    return all(_cell(value) == "" for value in values)


def _number(value, field: str) -> float | None:
    text = _cell(value).replace(",", "")
    if text == "":
        return None
    try:
        number = float(text)
    except ValueError as exc:
        raise WindTemplateError(f"{field} 不是数值：{text!r}") from exc
    if not math.isfinite(number):
        raise WindTemplateError(f"{field} 不是有限数值")
    return number


def _formula_guard(values: list, row: int) -> None:
    for value in values:
        if isinstance(value, str) and value.startswith("="):
            raise WindTemplateError(f"第 {row} 行含公式，模板只接受数值")


def _stream_rows(path: Path, fmt: str):
    """Yield template rows with strict streaming bounds and early termination.

    CSV is read incrementally and stops as soon as the row cap is crossed; XLSX sheets,
    columns and rows are bounded and rejected before materializing an oversized file.
    """
    if fmt == "csv":
        size = path.stat().st_size
        if size > MAX_CSV_BYTES:
            raise WindTemplateError("CSV 文件过大")
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as stream:
            reader = csv.reader(stream)
            for index, row in enumerate(reader):
                if index > MAX_ROWS + 2:
                    raise WindTemplateError(f"模板行数超过上限 {MAX_ROWS}")
                if len(row) > MAX_COLUMNS:
                    raise WindTemplateError(f"模板列数超过上限 {MAX_COLUMNS}")
                yield index + 1, row
        return
    # XLSX is a ZIP container: inspect the central directory before openpyxl inflates
    # anything.  Reject an archive whose uncompressed total or single member is beyond
    # the template envelope (a few MB of values; generous for legitimate templates).
    import zipfile
    try:
        with zipfile.ZipFile(path) as archive:
            members = [info for info in archive.infolist() if not info.is_dir()]
            total_size = sum(info.file_size for info in members)
            largest = max((info.file_size for info in members), default=0)
            if len(members) > 256 or total_size > MAX_XLSX_INFLATED_BYTES or largest > MAX_XLSX_MEMBER_BYTES:
                raise WindTemplateError("模板 XLSX 解压体积超限，已拒绝读取")
    except zipfile.BadZipFile as exc:
        raise WindTemplateError("无法读取 xlsx：不是有效的 XLSX 工作簿") from exc
    try:
        book = openpyxl.load_workbook(path, read_only=True, data_only=False)
    except WindTemplateError:
        raise
    except Exception as exc:
        raise WindTemplateError(f"无法读取 xlsx：{type(exc).__name__}") from exc
    try:
        if len(book.sheetnames) > MAX_SHEETS:
            raise WindTemplateError("工作簿工作表数量超过模板上限")
        sheet = book["wind_gap"] if "wind_gap" in book.sheetnames else book[book.sheetnames[0]]
        for index, row in enumerate(sheet.iter_rows(values_only=True)):
            if index == 0 and len(row) > MAX_COLUMNS:
                raise WindTemplateError(f"模板列数超过上限 {MAX_COLUMNS}")
            if index > MAX_SHEET_ROWS:
                raise WindTemplateError(f"模板行数超过上限 {MAX_ROWS}")
            if len(row) > MAX_COLUMNS:
                raise WindTemplateError(f"模板列数超过上限 {MAX_COLUMNS}")
            yield index + 1, list(row)
    finally:
        book.close()


def validate_wind_template(connection, path: Path, fmt: Literal["xlsx", "csv"], *,
                           now: float | None = None, db_key: str | None = None) -> dict:
    """Parse and validate a template; never writes business rows."""
    if fmt not in ("xlsx", "csv"):
        raise WindTemplateError("format must be xlsx or csv")
    row_iter = _stream_rows(Path(path), fmt)
    try:
        first_number, first_row = next(row_iter)
    except StopIteration:
        raise WindTemplateError("模板为空")
    header = [_cell(value).lower() for value in first_row]
    required = ["table", "bond_code", "trade_date"]
    missing = [column for column in required if column not in header]
    if missing:
        raise WindTemplateError(f"缺少列：{', '.join(missing)}")
    index = {column: position for position, column in enumerate(header) if column}
    per_table = {table: {"accepted": 0, "skipped_duplicate": 0, "conflict": 0, "errors": []}
                 for table in TABLES}
    accepted: dict[str, list[dict]] = {table: [] for table in TABLES}
    unknown: set[str] = set()
    known = {row[0] for row in connection.execute("SELECT bond_code FROM bonds")}
    seen: dict[tuple, dict] = {}
    total = 0
    def _iter_rest():
        for offset, row in row_iter:
            yield offset, row
    for offset, row in _iter_rest():
        if _is_blank_row(row):
            continue
        first = _cell(row[index.get("table", 0)])
        if first.startswith("#"):
            continue  # the explanatory line
        _formula_guard(row, offset)
        total += 1
        if total > MAX_ROWS:
            raise WindTemplateError(f"模板行数超过上限 {MAX_ROWS}")
        table = first
        if table not in TABLES:
            # A row naming any other table is a blocking error, not a parse abort: the user
            # should see which row is wrong and fix it, and nothing may be written.
            # Park the message on the first table's bucket so it surfaces without claiming a
            # write target; the overall error count blocks the commit.
            per_table[TABLES[0]]["errors"].append(
                {"row": offset, "reason": f"表名无效：{table!r}（只允许 {'/'.join(TABLES)}）"})
            continue
        def field(name):
            position = index.get(name)
            return row[position] if position is not None and position < len(row) else None
        code = _cell(field("bond_code"))
        day = _cell(field("trade_date"))
        if not BOND_CODE.fullmatch(code):
            per_table[table]["errors"].append({"row": offset, "reason": f"债券代码无效：{code!r}"})
            continue
        if not ISO_DATE.fullmatch(day):
            per_table[table]["errors"].append({"row": offset, "reason": f"日期无效：{day!r}"})
            continue
        try:
            date.fromisoformat(day)
        except ValueError:
            per_table[table]["errors"].append({"row": offset, "reason": f"日期无效：{day!r}"})
            continue
        if table == "wind_interbank_daily" and not code.endswith(".IB"):
            # Interbank quotes only exist for .IB. Exact balances, by contrast, are published
            # for exchange bonds too (the gap planner computes wind_out for every market), so
            # only this table is restricted.
            per_table[table]["errors"].append({
                "row": offset, "reason": "wind_interbank_daily 仅支持银行间债券（.IB）"})
            continue
        if code not in known:
            unknown.add(code)
            continue
        if table == "wind_interbank_daily":
            status = _cell(field("fetch_status")).upper()
            if status not in STATUSES:
                per_table[table]["errors"].append({"row": offset, "reason": f"fetch_status 无效：{status!r}"})
                continue
            try:
                price = _number(field("avg_clean_price"), "avg_clean_price")
                face = _number(field("face_volume_wan"), "face_volume_wan")
                amount = _number(field("amount_wan"), "amount_wan")
            except WindTemplateError as exc:
                per_table[table]["errors"].append({"row": offset, "reason": str(exc)})
                continue
            if status == "NO_TRADE":
                if any(value is not None for value in (price, face, amount)):
                    per_table[table]["errors"].append({
                        "row": offset, "reason": "NO_TRADE 行三个数值列必须留空"})
                    continue
            else:
                if price is None or face is None or amount is None or any(
                    value <= 0 for value in (price, face, amount)
                ):
                    per_table[table]["errors"].append({
                        "row": offset, "reason": "OK 行均价、成交面额与成交金额三项必须全部为正数"})
                    continue
                expected_yuan = face * 10000.0 * price / 100.0
                tolerance = max(100.0, expected_yuan * 0.005)
                if abs(amount * 10000.0 - expected_yuan) > tolerance:
                    per_table[table]["errors"].append({
                        "row": offset, "reason": "OK 行价、面额与金额不一致，禁止用推算值入库"})
                    continue
            record = {"bond_code": code, "trade_date": day, "fetch_status": status,
                      "avg_clean_price": price, "face_volume_wan": face, "amount_wan": amount}
        else:
            try:
                outstanding = _number(field("outstanding_wan"), "outstanding_wan")
            except WindTemplateError as exc:
                per_table[table]["errors"].append({"row": offset, "reason": str(exc)})
                continue
            if outstanding is None or outstanding <= 0:
                per_table[table]["errors"].append({"row": offset, "reason": "outstanding_wan 必须为正数"})
                continue
            record = {"bond_code": code, "trade_date": day, "outstanding_wan": outstanding}
        key = (table, code, day)
        if key in seen:
            # Compare values only: the cached entry also carries the source row number.
            previous = {k: v for k, v in seen[key].items() if k != "_row"}
            if previous == record:
                per_table[table]["skipped_duplicate"] += 1
            else:
                per_table[table]["conflict"] += 1
                per_table[table]["errors"].append({
                    "row": offset, "reason": f"同一 (债券, 日期) 与第 {seen[key]['_row']} 行取值不同"})
            continue
        seen[key] = {**record, "_row": offset}
        accepted[table].append(record)
        per_table[table]["accepted"] += 1

    blocked = sorted(unknown)
    # Any error row or conflict blocks the commit: a partially applied gap file would make
    # the next estimate silently disagree with what the user believes they imported.
    errors = sum(len(value["errors"]) for value in per_table.values())
    can_commit = not blocked and errors == 0 and any(value["accepted"] for value in per_table.values())
    preview = {
        "tables": per_table,
        "blocked_unknown_bonds": blocked,
        "can_commit": can_commit,
        "total_rows": total,
        "accepted_rows": sum(value["accepted"] for value in per_table.values()),
        "error_rows": errors,
    }
    if not can_commit:
        return {**preview, "preview_token": None}
    token = secrets.token_hex(16)
    _cache(db_key).save(token, accepted, now=now)
    return {**preview, "preview_token": token}


# -------------------------------------------------------------------- commit
class _TokenCache:
    """Process-local token store for validated rows.

    The token is what lets the UI say "commit exactly what I just saw". It is bound to one
    database file and expires; restarting the process invalidates every outstanding token,
    which is correct because the validated rows lived in memory only.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, dict] = {}

    def save(self, token: str, accepted: dict[str, list[dict]], *, now: float | None = None) -> None:
        with self._lock:
            self._entries[token] = {"rows": accepted, "created": now if now is not None else time.time()}

    def take(self, token: str, *, now: float | None = None) -> dict[str, list[dict]]:
        current = now if now is not None else time.time()
        with self._lock:
            entry = self._entries.pop(token, None)
            # Reclaim every expired preview entry so stale caches do not accumulate.
            expired = [key for key, value in self._entries.items() if current - value["created"] >= TTL_SECONDS]
            for key in expired:
                self._entries.pop(key, None)
        if entry is None:
            raise WindTemplateError("预检令牌无效或已使用，请重新预检")
        if current - entry["created"] >= TTL_SECONDS:
            raise WindTemplateError("预检令牌已过期，请重新预检")
        return entry["rows"]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_CACHES: dict[str, _TokenCache] = {}
_CACHES_LOCK = threading.Lock()


def _cache(db_key: str | None) -> _TokenCache:
    key = str(db_key or "default")
    with _CACHES_LOCK:
        if key not in _CACHES:
            _CACHES[key] = _TokenCache()
        return _CACHES[key]


def invalidate_db_cache(db_key: str | None = None) -> int:
    """Drop pending preview tokens after a template/DB change or drawer close."""
    cache = _cache(db_key)
    with cache._lock:
        count = len(cache._entries)
        cache._entries.clear()
    return count


def commit_wind_template(connection, preview_token: str, *, now: float | None = None,
                         db_key: str | None = None) -> dict:
    """Write the validated rows; never overwrites exact/answered rows."""
    rows = _cache(db_key).take(preview_token, now=now)
    known = {row[0] for row in connection.execute("SELECT bond_code FROM bonds")}
    present = {code for table_rows in rows.values() for code in (row["bond_code"] for row in table_rows)}
    missing = sorted(present - known)
    if missing:
        # A bond deleted after preview: refuse the whole commit, do not write orphans.
        raise WindTemplateUnknownBonds("预检后债券已被删除，请重新预检", missing)
    written = {"wind_interbank_daily": 0, "historical_outstanding": 0, "upgraded_approx": 0}
    imported_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    try:
        connection.execute("BEGIN IMMEDIATE")
        # Re-check existence under the write lock before any row is inserted.
        locked_known = {row[0] for row in connection.execute("SELECT bond_code FROM bonds")}
        locked_missing = sorted(present - locked_known)
        if locked_missing:
            raise WindTemplateUnknownBonds("预检后债券已被删除，请重新预检", locked_missing)
        for record in rows["wind_interbank_daily"]:
            existing = connection.execute(
                "SELECT fetch_status FROM wind_interbank_daily WHERE bond_code=? AND trade_date=?",
                (record["bond_code"], record["trade_date"]),
            ).fetchone()
            if existing is not None:
                continue  # OK/NO_TRADE already answered: never overwrite
            connection.execute(
                "INSERT INTO wind_interbank_daily(bond_code,trade_date,fetch_status,avg_clean_price,"
                "face_volume_wan,amount_wan,source_label,imported_at) VALUES(?,?,?,?,?,?,?,?)",
                (record["bond_code"], record["trade_date"], record["fetch_status"],
                 record["avg_clean_price"], record["face_volume_wan"], record["amount_wan"],
                 "Wind 模板补数", imported_at),
            )
            written["wind_interbank_daily"] += 1
        for record in rows["historical_outstanding"]:
            existing = connection.execute(
                "SELECT is_approx, source_label FROM historical_outstanding WHERE bond_code=? AND trade_date=?",
                (record["bond_code"], record["trade_date"]),
            ).fetchone()
            if existing is not None and int(existing[0]) == 0 and not str(existing[1] or "").startswith("待核"):
                continue  # already exact
            if existing is not None:
                connection.execute(
                    "UPDATE historical_outstanding SET outstanding_wan=?, is_approx=0, source_label=?, imported_at=? "
                    "WHERE bond_code=? AND trade_date=?",
                    (record["outstanding_wan"], "Wind 模板补数", imported_at,
                     record["bond_code"], record["trade_date"]),
                )
                written["upgraded_approx"] += 1
            else:
                connection.execute(
                    "INSERT INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,"
                    "source_label,imported_at) VALUES(?,?,?,0,?,?)",
                    (record["bond_code"], record["trade_date"], record["outstanding_wan"],
                     "Wind 模板补数", imported_at),
                )
                written["historical_outstanding"] += 1
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return written
