"""Historical outstanding-balance unit identity and versioned migration rules.

The database column is named ``outstanding_wan``, but the frozen golden fixture and the
pre-2026-12-16 Wind ingestion path stored ``b_info_outstandingbalance`` (亿元) without the
x10000 conversion.  Correct providers now write 万元 once at the source boundary.

A source label alone can never decide a row's unit: a correct new row and a legacy row
both use ``Wind Excel``.  This module keeps one verifiable classification function used by
the migration script, cold-start provenance handling, package metadata and query filters:

  * frozen golden row identity (bond/date/value/label/timestamp) -> legacy 亿元 row;
  * pre-cutover provider timestamp (before 2026-12-16T00:00:00Z) -> legacy provider version;
  * cutover-or-later rows, explicit converted labels, DM/template/package rows -> current 万元;
  * anything with insufficient evidence -> pending review (never scaled, never a reliable
    exact turnover denominator).
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from backend.app.paths import resolve_resource_path

UNIT_KEY = "balance_unit_version"
ORIGIN_KEY = "balance_unit_origin"
MIGRATION_KEY = "balance_wan_unit_migration_v2"
PENDING_KEY = "balance_pending_rows"
UNIT_WAN = "wan_v2"
UNIT_LEGACY = "yi_v1"
UNIT_UNKNOWN = "unknown"
LEGACY_CUTOFF = "2026-12-16T00:00:00Z"
FROZEN_TS = "2026-12-06T00:00:00Z"
LEGACY_LABELS = ("Wind", "Wind Excel")
CONVERTED_SUFFIX = "（已换算万元）"
PENDING_PREFIX = "待核："
WAN_LABEL_HINTS = ("模板", "DM", "数据包", "近似", "已换算")
EXACT_BALANCE_SQL = "is_approx=0 AND source_label NOT LIKE '待核%'"

_PROVENANCE_FILENAME = ".observatory-cold-start.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def golden_identities() -> dict[tuple[str, str], tuple]:
    """Frozen golden rows keyed by (bond_code, trade_date); read-only.

    The fixture is the evidence used to recognise legacy rows in isolated copies; it is
    never modified.  If the resource is unavailable (e.g. a custom installation), callers
    fall back to the version/timestamp rules.
    """
    try:
        path = Path(resolve_resource_path("golden_observatory.sqlite"))
    except Exception:
        return {}
    if not path.is_file():
        return {}
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
        try:
            rows = connection.execute(
                "SELECT bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at "
                "FROM historical_outstanding"
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.DatabaseError:
        return {}
    return {(row[0], row[1]): tuple(row[2:]) for row in rows}


def _parse_time(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _cutoff() -> datetime:
    parsed = _parse_time(LEGACY_CUTOFF)
    assert parsed is not None
    return parsed


def classify_row(row: dict | sqlite3.Row, *, golden: dict | None = None) -> dict:
    """Classify one ``historical_outstanding`` row without guessing by magnitude.

    Returns ``{"action": "scale"|"current"|"other"|"pending", "reason": str}``.
    ``scale`` means legacy 亿元 and eligible for x10000; ``current``/``other`` must never be
    scaled; ``pending`` is evidence-insufficient and is excluded from exact denominators.
    """
    values = dict(row)
    label = str(values.get("source_label") or "").strip()
    imported_at = str(values.get("imported_at") or "").strip()
    approx = int(values.get("is_approx") or 0)
    code, day = str(values.get("bond_code") or ""), str(values.get("trade_date") or "")
    value = values.get("outstanding_wan")
    if approx:
        return {"action": "other", "reason": "近似发行规模，不是 Wind 精确余额" if "DM" not in label else "DM 近似"}
    if label.startswith(PENDING_PREFIX):
        return {"action": "pending", "reason": "既有待核标记"}
    if "已换算" in label or "万元迁移" in label or label.endswith("（万元）"):
        return {"action": "current", "reason": "已标注换算版本"}
    if any(hint in label for hint in WAN_LABEL_HINTS):
        return {"action": "other", "reason": "非 Wind 精确来源或模板/包数据"}
    golden_map = golden if golden is not None else golden_identities()
    frozen = golden_map.get((code, day))
    if frozen is not None:
        frozen_value, frozen_approx, frozen_label, frozen_ts = frozen
        if (
            int(frozen_approx) == 0
            and _close(value, frozen_value)
            and label == str(frozen_label)
            and imported_at == str(frozen_ts)
        ):
            return {"action": "scale", "reason": "与冻结黄金样本记录身份一致（旧亿元）"}
    if label in LEGACY_LABELS:
        parsed = _parse_time(imported_at)
        if parsed is not None and parsed < _cutoff():
            return {"action": "scale", "reason": "换算切点前的旧 Wind 驱动版本"}
        if parsed is not None and parsed >= _cutoff():
            return {"action": "current", "reason": "换算切点后的万元写入版本"}
        return {"action": "pending", "reason": "来源标签无法核验版本或时间"}
    return {"action": "pending", "reason": "未知来源标签，证据不足"}


def _close(left, right) -> bool:
    try:
        return abs(float(left) - float(right)) <= 1e-9
    except (TypeError, ValueError):
        return left == right


def read_meta(connection: sqlite3.Connection, key: str) -> str | None:
    try:
        row = connection.execute("SELECT value FROM schema_meta WHERE key=?", (key,)).fetchone()
    except sqlite3.DatabaseError:
        return None
    return row[0] if row else None


def write_meta(connection: sqlite3.Connection, key: str, value: str) -> None:
    connection.execute(
        "INSERT INTO schema_meta(key,value,updated_at) VALUES(?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
        (key, value, _now()),
    )


def unit_version(connection: sqlite3.Connection) -> str | None:
    value = read_meta(connection, UNIT_KEY)
    return value or None


def detect_unit_for_rows(rows: list[dict | sqlite3.Row]) -> dict | None:
    """Classify a specific set of ``historical_outstanding`` rows (e.g. a selection export)."""
    if not rows:
        return None
    actions = [classify_row(row)["action"] for row in rows]
    if all(action in ("scale", "other") for action in actions) and "scale" in actions:
        return {"version": UNIT_LEGACY, "source": "record_identity"}
    if not any(action in ("scale", "pending") for action in actions):
        return {"version": UNIT_WAN, "source": "record_identity"}
    return {"version": UNIT_UNKNOWN, "source": "ambiguous"}


def detect_unit(connection: sqlite3.Connection) -> dict:
    """Return a best-effort unit descriptor for a database (read-only)."""
    version = unit_version(connection)
    if version:
        return {"version": version, "source": read_meta(connection, ORIGIN_KEY) or "schema_meta"}
    try:
        rows = connection.execute(
            "SELECT bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at "
            "FROM historical_outstanding"
        ).fetchall()
    except sqlite3.OperationalError:
        # Partial/absent tables (e.g. a minimal workbook package) carry no balance unit
        # evidence; treat as unknown rather than crashing preview.
        return {"version": UNIT_UNKNOWN, "source": "table_missing"}
    if not rows:
        return {"version": UNIT_UNKNOWN, "source": "empty", "empty": True}
    actions = [classify_row(row)["action"] for row in rows]
    if all(action in ("scale", "other") for action in actions) and "scale" in actions:
        return {"version": UNIT_LEGACY, "source": "record_identity"}
    if not any(action in ("scale", "pending") for action in actions):
        # DM-only / template rows: no legacy exact Wind balance exists.
        return {"version": UNIT_WAN, "source": "record_identity"}
    return {"version": UNIT_UNKNOWN, "source": "ambiguous"}


def unit_warning(version: str | None) -> str | None:
    if version == UNIT_WAN:
        return None
    if version == UNIT_LEGACY:
        return "数据包携带旧版亿元口径的精确存量，未自动换算；请先核对或迁移后再用于换手率"
    return "数据包或数据库未携带历史存量单位版本，相关记录按未知处理并排除于精确换手率分母之外"


def exact_balance_condition(alias: str = "") -> str:
    """SQL predicate excluding pending-review rows from exact denominators."""
    prefix = f"{alias}." if alias else ""
    return f"{prefix}is_approx=0 AND {prefix}source_label NOT LIKE '待核%'"


# --------------------------------------------------------------- provenance
def provenance_path(db_path: Path) -> Path:
    return Path(db_path).expanduser().resolve().parent / _PROVENANCE_FILENAME


def write_cold_start_provenance(db_path: Path, source_sha256: str) -> None:
    path = provenance_path(db_path)
    if path.exists():
        return
    target = Path(db_path).expanduser().resolve()
    payload = {
        "kind": "bond_observatory_frozen_golden_copy",
        "source_sha256": source_sha256,
        "target": str(target),
        "created_at": _now(),
    }
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def is_frozen_copy(db_path: Path) -> bool:
    path = provenance_path(db_path)
    if not path.is_file():
        return False
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    target = Path(db_path).expanduser().resolve()
    return (
        payload.get("kind") == "bond_observatory_frozen_golden_copy"
        and Path(str(payload.get("target") or "")).expanduser().resolve() == target
    )


def maybe_convert_frozen_copy(db_path: Path) -> dict | None:
    """Apply the versioned unit conversion once to a confirmed fresh frozen copy.

    Historical user databases and external packages have no provenance marker and are
    never auto-converted.  The bundled golden fixture itself is never opened writable.
    """
    path = Path(db_path).expanduser().resolve()
    golden = Path(resolve_resource_path("golden_observatory.sqlite")).resolve()
    try:
        if path == golden or (path.exists() and golden.exists() and os.path.samefile(path, golden)):
            return None
    except OSError:
        pass
    if not path.is_file() or not is_frozen_copy(path):
        return None
    connection = sqlite3.connect(path)
    try:
        if read_meta(connection, MIGRATION_KEY) or read_meta(connection, UNIT_KEY) == UNIT_WAN:
            return None
        rows = connection.execute(
            "SELECT bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at "
            "FROM historical_outstanding ORDER BY bond_code,trade_date"
        ).fetchall()
        golden_map = golden_identities()
        columns = ("bond_code", "trade_date", "outstanding_wan", "is_approx", "source_label", "imported_at")
        planned = []
        for row in rows:
            record = dict(zip(columns, row))
            decision = classify_row(record, golden=golden_map)
            if decision["action"] == "scale":
                planned.append((record["bond_code"], record["trade_date"], record["source_label"]))
        if not planned:
            return None
        connection.execute("BEGIN IMMEDIATE")
        for code, day, label in planned:
            connection.execute(
                "UPDATE historical_outstanding SET outstanding_wan=outstanding_wan*10000.0, "
                "source_label=? WHERE bond_code=? AND trade_date=? AND source_label=?",
                (f"{label}{CONVERTED_SUFFIX}", code, day, label),
            )
        write_meta(connection, UNIT_KEY, UNIT_WAN)
        write_meta(connection, ORIGIN_KEY, "cold_start_frozen_copy")
        write_meta(connection, MIGRATION_KEY, json.dumps({
            "scaled_rows": len(planned), "source": "frozen_copy", "at": _now(),
        }, ensure_ascii=False))
        connection.commit()
        return {"applied": True, "scaled_rows": len(planned), "version": UNIT_WAN}
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
