from __future__ import annotations

import os
import math
import re
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from backend.app.paths import resolve_resource_path
from backend.app.services import package_io, workspace_store


MAX_SQL_ROWS = 1000
MAX_EXPORT_ROWS = 100000
DEFAULT_SQL_ROWS = 200
DEFAULT_QUERY_TIMEOUT_MS = 5000
DEFAULT_EXPORT_TIMEOUT_MS = 30000
BLOCKED_TABLES = frozenset({"import_plans", "import_plan_items"})
ALLOWED_TABLES = frozenset(package_io.TABLE_ORDER) | {"schema_meta"}

CALIBER_WARNINGS: tuple[str, ...] = (
    "金额与面额统一单位为万元：issue_size_wan、outstanding_wan、volume_wan、face_volume_wan、amount_wan 均为万元；展示为亿元须除以 10000。",
    "wind_interbank_daily.fetch_status = 'NO_TRADE' 代表确认无成交，avg_clean_price / face_volume_wan / amount_wan 必为 NULL，严禁当作 0 参与均值计算。",
    "dm_valuations 与 dm_trades 须严格区分 YTM（ytm_pct 到期收益率）与 YTE（yte_pct 行权收益率）；使用 display_yield_pct 时必须按 yield_basis 分组，严禁混算。",
    "historical_outstanding.is_approx = 1 表示近似推算值，报告中须披露近似值覆盖情况。",
)

_ALLOWED_START_RE = re.compile(r"^(SELECT|WITH)\b", re.IGNORECASE)
_ILLEGAL_SHEET_CHARS_RE = re.compile(r"[\\/?*\[\]:]")
_SQLITE_RECURSIVE = getattr(sqlite3, "SQLITE_RECURSIVE", None)


class AgentToolError(ValueError):
    """Raised when an agent tool call violates safety rules or input constraints."""


def _build_column_chinese_map() -> dict[str, str]:
    """Build a best-effort column_name -> Chinese header label map from TABLE_DICTIONARY."""
    mapping: dict[str, str] = {}
    for table, (_, _, cols) in package_io.TABLE_DICTIONARY.items():
        for col, (label, unit, _) in cols.items():
            if col not in mapping:
                mapping[col] = f"{label}（{unit}）" if unit else label
    return mapping


def _strip_sql_comments(sql: str) -> str:
    """Strip SQL -- and /* */ comments while preserving single/double quoted literals."""
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                cur = sql[i]
                out.append(cur)
                i += 1
                if cur == quote:
                    if i < n and sql[i] == quote:
                        out.append(sql[i])
                        i += 1
                    else:
                        break
        elif ch == "-" and nxt == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
        elif ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            if i + 1 >= n:
                raise AgentToolError("SQL 块注释未正确闭合")
            i += 2
            out.append(" ")
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _has_internal_semicolon(sql: str) -> bool:
    """Return True if sql contains a semicolon outside quoted literals."""
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                cur = sql[i]
                i += 1
                if cur == quote:
                    if i < n and sql[i] == quote:
                        i += 1
                    else:
                        break
        elif ch == ";":
            return True
        else:
            i += 1
    return False


def _validate_and_normalize_sql(sql: str) -> str:
    if not isinstance(sql, str):
        raise AgentToolError("SQL 必须是字符串")
    cleaned = _strip_sql_comments(sql).strip()
    if not cleaned:
        raise AgentToolError("SQL 不能为空")
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()
    if not cleaned:
        raise AgentToolError("SQL 不能为空")
    if _has_internal_semicolon(cleaned):
        raise AgentToolError("仅允许执行单条只读 SQL 语句，禁止分号多语句拼接")
    if not _ALLOWED_START_RE.match(cleaned):
        raise AgentToolError("仅允许以 SELECT 或 WITH 开头的只读查询")
    return cleaned


def _open_strict_readonly(db_path: Path | str) -> sqlite3.Connection:
    resolved = Path(db_path).expanduser().resolve()
    if not resolved.exists():
        raise AgentToolError(f"数据库文件不存在: {resolved}")
    try:
        conn = sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True, timeout=5)
    except sqlite3.DatabaseError as exc:
        raise AgentToolError(f"无法以只读模式打开数据库: {exc}") from exc
    try:
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
    except sqlite3.DatabaseError as exc:
        conn.close()
        raise AgentToolError(f"初始化只读连接失败: {exc}") from exc
    return conn


def list_tables(db_path: Path | str) -> list[dict[str, Any]]:
    """Return metadata and live row counts for the 9 business tables."""
    conn = _open_strict_readonly(db_path)
    try:
        result: list[dict[str, Any]] = []
        for table in package_io.TABLE_ORDER:
            if table in BLOCKED_TABLES:
                continue
            cn_name, default_source, _ = package_io.TABLE_DICTIONARY[table]
            row = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()
            result.append(
                {
                    "table": table,
                    "chinese_name": cn_name,
                    "default_source": default_source,
                    "row_count": int(row[0]) if row else 0,
                }
            )
        return result
    except sqlite3.DatabaseError as exc:
        raise AgentToolError(f"读取表清单失败: {exc}") from exc
    finally:
        conn.close()


def get_schema_dictionary(tables: list[str] | None = None) -> dict[str, Any]:
    """Return the business table schema dictionary with units and caliber warnings."""
    if tables is None:
        selected = list(package_io.TABLE_ORDER)
    else:
        if not isinstance(tables, (list, tuple)):
            raise AgentToolError("tables 参数必须是表名数组")
        selected = []
        for name in tables:
            if not isinstance(name, str):
                raise AgentToolError(f"非法表名: {name!r}")
            cleaned = name.strip()
            if cleaned in BLOCKED_TABLES:
                raise AgentToolError(f"内部表禁止访问: {cleaned}")
            if cleaned not in package_io.TABLE_DICTIONARY:
                raise AgentToolError(f"未知业务表: {cleaned}")
            if cleaned not in selected:
                selected.append(cleaned)

    tables_payload: dict[str, Any] = {}
    for table in selected:
        cn_name, default_source, col_defs = package_io.TABLE_DICTIONARY[table]
        columns_payload = {
            col: {
                "chinese_name": label,
                "unit": unit,
                "note": note,
            }
            for col, (label, unit, note) in col_defs.items()
        }
        tables_payload[table] = {
            "chinese_name": cn_name,
            "default_source": default_source,
            "primary_key": list(package_io.PRIMARY_KEYS.get(table, ())),
            "columns": columns_payload,
        }

    return {
        "tables": tables_payload,
        "caliber_warnings": list(CALIBER_WARNINGS),
    }


def list_saved_workspaces(data_dir: Path | str, query: str = "") -> list[dict[str, Any]]:
    """Read saved workspaces and optionally filter case-insensitively by keyword."""
    try:
        items = workspace_store.list_workspaces(Path(data_dir))
    except workspace_store.WorkspaceStoreError as exc:
        raise AgentToolError(f"读取自选方案失败: {exc}") from exc

    needle = (query or "").strip().lower()
    if not needle:
        return items

    matched: list[dict[str, Any]] = []
    for item in items:
        haystack_parts: list[str] = [
            str(item.get("name") or ""),
            str(item.get("note") or ""),
        ]
        summary = item.get("summary")
        if isinstance(summary, dict):
            preview = summary.get("bondCodesPreview")
            if isinstance(preview, list):
                haystack_parts.extend(str(code) for code in preview)
        snapshot = item.get("snapshot")
        if isinstance(snapshot, dict):
            config = snapshot.get("config")
            if isinstance(config, dict):
                ids = config.get("ids")
                if isinstance(ids, list):
                    haystack_parts.extend(str(val) for val in ids)
        if any(needle in part.lower() for part in haystack_parts):
            matched.append(item)
    return matched


def run_readonly_sql(
    db_path: Path | str,
    sql: str,
    max_rows: int = DEFAULT_SQL_ROWS,
    timeout_ms: int = DEFAULT_QUERY_TIMEOUT_MS,
    row_cap: int = MAX_SQL_ROWS,
) -> dict[str, Any]:
    """Execute a single guarded read-only SELECT/WITH SQL query."""
    cleaned_sql = _validate_and_normalize_sql(sql)

    try:
        effective_max = int(max_rows)
    except (TypeError, ValueError) as exc:
        raise AgentToolError("max_rows 必须是整数") from exc
    try:
        effective_cap = max(1, int(row_cap))
    except (TypeError, ValueError) as exc:
        raise AgentToolError("row_cap 必须是整数") from exc
    effective_max = max(1, min(effective_max, effective_cap))

    try:
        effective_timeout = int(timeout_ms)
    except (TypeError, ValueError) as exc:
        raise AgentToolError("timeout_ms 必须是整数") from exc
    effective_timeout = max(50, effective_timeout)

    conn = _open_strict_readonly(db_path)
    blocked_reason: list[str] = []
    try:
        schema_rows = conn.execute(
            "SELECT lower(name) FROM sqlite_master WHERE type IN ('table', 'view')"
        ).fetchall()
    except sqlite3.DatabaseError:
        schema_rows = []
    disallowed_tables = (
        {str(r[0]) for r in schema_rows if r and r[0]}
        | {"sqlite_master", "sqlite_schema", "sqlite_temp_master", "sqlite_temp_schema"}
        | BLOCKED_TABLES
    ) - ALLOWED_TABLES

    def _readonly_authorizer(action: int, arg1: Any, arg2: Any, dbname: Any, source: Any) -> int:
        if action == sqlite3.SQLITE_SELECT or action == sqlite3.SQLITE_FUNCTION:
            return sqlite3.SQLITE_OK
        if _SQLITE_RECURSIVE is not None and action == _SQLITE_RECURSIVE:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            table_name = str(arg1 or "").lower()
            if table_name in ALLOWED_TABLES:
                return sqlite3.SQLITE_OK
            if dbname is None and str(arg2 or "") == "" and table_name not in disallowed_tables and not table_name.startswith(("sqlite_", "pragma_")):
                return sqlite3.SQLITE_OK
            blocked_reason.append(f"禁止访问非白名单表: {table_name}")
            return sqlite3.SQLITE_DENY
        blocked_reason.append(f"禁止执行非只读操作 (authorizer action={action})")
        return sqlite3.SQLITE_DENY

    started = time.monotonic()

    def _progress_handler() -> int:
        elapsed_ms = (time.monotonic() - started) * 1000.0
        return 1 if elapsed_ms > effective_timeout else 0

    try:
        conn.set_authorizer(_readonly_authorizer)
        conn.set_progress_handler(_progress_handler, 10000)
        cursor = conn.execute(cleaned_sql)
        columns = [desc[0] for desc in (cursor.description or ())]
        fetched = cursor.fetchmany(effective_max + 1)
        truncated = len(fetched) > effective_max
        rows = [list(row) for row in fetched[:effective_max]]
        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        return {
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
            "elapsed_ms": elapsed_ms,
        }
    except sqlite3.OperationalError as exc:
        if blocked_reason:
            raise AgentToolError(blocked_reason[0]) from exc
        msg = str(exc)
        if "interrupted" in msg.lower():
            raise AgentToolError(f"查询超时（超过 {effective_timeout}ms）") from exc
        raise AgentToolError(f"SQL 执行失败: {msg}") from exc
    except sqlite3.DatabaseError as exc:
        if blocked_reason:
            raise AgentToolError(blocked_reason[0]) from exc
        raise AgentToolError(f"SQL 执行失败: {exc}") from exc
    finally:
        conn.set_progress_handler(None, 0)
        conn.set_authorizer(None)
        conn.close()


def _sanitize_sheet_name(sheet_name: str | None) -> str:
    raw = _ILLEGAL_SHEET_CHARS_RE.sub("_", (sheet_name or "")).strip(" \t\r\n'")
    sanitized = raw[:31].strip(" \t\r\n'")
    return sanitized or "查询结果"


def _escape_formula(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, str) and package_io.FORMULA.match(value):
        return "'" + value
    return value


def export_query_to_xlsx(
    db_path: Path | str,
    data_dir: Path | str,
    sql: str,
    out_path: str | None = None,
    sheet_name: str = "查询结果",
    chinese_headers: bool = True,
    max_rows: int = MAX_EXPORT_ROWS,
    timeout_ms: int = DEFAULT_EXPORT_TIMEOUT_MS,
) -> dict[str, Any]:
    """Run a guarded read-only SQL query and export results to an .xlsx workbook."""
    exports_root = (Path(data_dir).expanduser().resolve() / "exports").resolve()
    if out_path is not None and str(out_path).strip():
        raw_path = Path(str(out_path).strip()).expanduser()
        candidate = raw_path if raw_path.is_absolute() else (exports_root / raw_path)
        target = candidate.resolve()
        if target.suffix.lower() != ".xlsx":
            raise AgentToolError("导出文件路径必须以 .xlsx 结尾")
        if not target.is_relative_to(exports_root):
            raise AgentToolError("导出路径必须位于受控 exports 目录内")
    else:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")[:-3]
        target = exports_root / f"query_{ts}.xlsx"

    result = run_readonly_sql(
        db_path,
        sql,
        max_rows=max_rows,
        timeout_ms=timeout_ms,
        row_cap=MAX_EXPORT_ROWS,
    )
    target.parent.mkdir(parents=True, exist_ok=True)

    columns: list[str] = result["columns"]
    safe_sheet = _sanitize_sheet_name(sheet_name)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = safe_sheet
    try:
        if columns:
            if chinese_headers:
                zh_map = _build_column_chinese_map()
                sheet.append([_escape_formula(zh_map.get(col, col)) for col in columns])
            sheet.append([_escape_formula(col) for col in columns])
        for row in result["rows"]:
            sheet.append([_escape_formula(val) for val in row])

        tmp_fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}_", suffix=".tmp")
        os.close(tmp_fd)
        tmp_path = Path(tmp_name)
        try:
            workbook.save(tmp_path)
            os.replace(tmp_path, target)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise
    finally:
        workbook.close()

    return {
        "file_path": str(target.resolve()),
        "row_count": result["row_count"],
        "truncated": result["truncated"],
        "columns": columns,
    }


def _parse_skill_file(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    if not raw.startswith("---"):
        raise AgentToolError(f"Skill 文件缺少 frontmatter: {path.name}")
    parts = raw.split("---", 2)
    if len(parts) < 3:
        raise AgentToolError(f"Skill frontmatter 格式无效: {path.name}")
    header_text, body = parts[1], parts[2].strip()
    meta: dict[str, str] = {}
    for line in header_text.splitlines():
        stripped = line.strip()
        if not stripped or ":" not in stripped:
            continue
        key, val = stripped.split(":", 1)
        meta[key.strip()] = val.strip()
    skill_id = meta.get("skill_id") or path.stem
    raw_tags = meta.get("tags", "")
    tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
    return {
        "skill_id": skill_id,
        "title": meta.get("title", skill_id),
        "when_to_use": meta.get("when_to_use", ""),
        "tags": tags,
        "content": body,
    }


def list_skills() -> list[dict[str, Any]]:
    """List metadata for all built-in Markdown skills sorted by skill_id."""
    skills_dir = resolve_resource_path("skills")
    if not skills_dir.exists():
        return []
    skills: list[dict[str, Any]] = []
    for path in sorted(skills_dir.glob("*.md")):
        parsed = _parse_skill_file(path)
        skills.append(
            {
                "skill_id": parsed["skill_id"],
                "title": parsed["title"],
                "when_to_use": parsed["when_to_use"],
                "tags": parsed["tags"],
            }
        )
    skills.sort(key=lambda item: item["skill_id"])
    return skills


def get_skill(skill_id: str) -> dict[str, Any]:
    """Return metadata and full markdown body for a built-in skill by skill_id."""
    target_id = (skill_id or "").strip()
    if not target_id:
        raise AgentToolError("skill_id 不能为空")
    skills_dir = resolve_resource_path("skills")
    if skills_dir.exists():
        for path in sorted(skills_dir.glob("*.md")):
            parsed = _parse_skill_file(path)
            if parsed["skill_id"] == target_id:
                return parsed
    raise AgentToolError(f"未找到内置 Skill: {target_id}")
