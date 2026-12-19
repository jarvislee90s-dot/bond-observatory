"""ChinaBond curve sync service: fetch the official curves into the local tables.

Pure public HTTP through :class:`ChinaBondProvider` (which reuses
``workflow/curve_chinabond.py``); no Wind, no cloud, no Phase-3 sync. Positive control runs
against the currently stored nodes, and a failed control changes no coverage.

``POST /api/import/curves/sync`` uses this with the local registry as the family list.
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import date, timedelta

from backend.app.providers.chinabond_provider import ChinaBondProvider, split_windows
from backend.app.providers.base import NormalizedBatch

#: Default window when the caller does not name one: continue from the stored coverage.
MAX_SYNC_DAYS = 65


class CurveSyncError(RuntimeError):
    pass


def _registry_rows(connection: sqlite3.Connection) -> list[dict]:
    rows = []
    for row in connection.execute("SELECT * FROM curve_registry ORDER BY family"):
        record = dict(row)
        tenors = record.get("tenors_json") or "[]"
        try:
            parsed = json.loads(tenors) if isinstance(tenors, str) else list(tenors)
        except ValueError:
            parsed = []
        rows.append({
            "curve_id": record["curve_id"],
            "family": record["family"],
            "curve_type": record.get("curve_type"),
            "tenors": parsed,
            # The local id is not the official code. The frozen workbook pipeline stored the
            # official code in the registry family only for verified rows; the provider
            # resolves families against the official tree by exact name, so the provider code
            # is the family here and a mismatch is refused rather than guessed.
            "provider_code": record["family"],
        })
    return rows


def _baseline(connection: sqlite3.Connection, control_day: str | None) -> list[dict]:
    if not control_day:
        return []
    rows = connection.execute(
        "SELECT r.family, b.trade_date, b.tenor_years, b.yield_pct FROM benchmark_curves b "
        "JOIN curve_registry r ON r.curve_id=b.curve_id WHERE b.trade_date=? ORDER BY r.family, b.tenor_years",
        (control_day,),
    ).fetchall()
    return [{"family": row[0], "date": row[1], "tenor": row[2], "value": row[3]} for row in rows]


def _family_interior_gap(connection: sqlite3.Connection, curve_id: str,
                         first_day: str, last_day: str,
                         registered_tenors: list[float] | None = None) -> str | None:
    """Earliest open day inside ``first..last`` missing a required tenor.

    Combines the family's registered tenors (intersected with tenors actually observed
    for the family) and the intersection of all preceding vs following stored grids
    (``union(before) & union(after)``).  Using the full preceding/following spans
    instead of only immediate neighbors ensures consecutive open days missing the
    same tenor are always caught.
    """
    if not first_day or not last_day:
        return None
    open_days = [row[0] for row in connection.execute(
        "SELECT DISTINCT trade_date FROM market_calendar WHERE is_open=1 "
        "AND trade_date BETWEEN ? AND ? ORDER BY trade_date", (first_day, last_day)
    )]
    if not open_days:
        return None
    grids: dict[str, set[float]] = defaultdict(set)
    for day, tenor in connection.execute(
        "SELECT trade_date, tenor_years FROM benchmark_curves WHERE curve_id=? "
        "AND trade_date BETWEEN ? AND ? ORDER BY trade_date",
        (curve_id, first_day, last_day),
    ):
        grids[day].add(round(float(tenor), 2))
    sorted_grids = sorted(grids.items())
    if not sorted_grids:
        return None
    all_observed = set().union(*(g for _, g in sorted_grids))
    reg_set = {round(float(t), 2) for t in (registered_tenors or [])} & all_observed
    for day in open_days:
        before = [g for d, g in sorted_grids if d < day]
        after = [g for d, g in sorted_grids if d > day]
        before_union = set().union(*before) if before else set()
        after_union = set().union(*after) if after else set()
        if before and after:
            span_req = before_union & after_union
        elif before:
            span_req = before[-1]
        elif after:
            span_req = after[0]
        else:
            span_req = set()
        required = reg_set | span_req
        if day in grids:
            if required and not required.issubset(grids[day]):
                return day
        else:
            if required:
                return day
    return None


def stored_coverage(connection: sqlite3.Connection) -> dict:
    """Shared continuous coverage boundary across registered families.

    The incremental start is the day after the earliest family's own continuous boundary
    (its cross-window coverage gap / earliest missing registered tenor inside its stored
    span / registry end), never the global max date — a lagging family must not be
    skipped because another family is ahead.
    """
    families = connection.execute(
        "SELECT curve_id, coverage_end, tenors_json FROM curve_registry ORDER BY curve_id"
    ).fetchall()
    per_family = {}
    per_family_gap = {}
    for curve_id, registry_end, tenors_json in families:
        actual = connection.execute(
            "SELECT max(trade_date) FROM benchmark_curves WHERE curve_id=?", (curve_id,)
        ).fetchone()[0]
        first = connection.execute(
            "SELECT min(trade_date) FROM benchmark_curves WHERE curve_id=?", (curve_id,)
        ).fetchone()[0]
        try:
            reg_tenors = json.loads(tenors_json or "[]") if isinstance(tenors_json, str) else list(tenors_json or [])
        except ValueError:
            reg_tenors = []
        interior = _family_interior_gap(connection, curve_id, first, actual, reg_tenors) if actual else None
        if interior:
            per_family_gap[curve_id] = interior
            boundary = (date.fromisoformat(interior) - timedelta(days=1)).isoformat()
        elif registry_end and actual and registry_end < actual:
            boundary = registry_end
        elif registry_end and not actual:
            boundary = registry_end
        else:
            boundary = actual or registry_end
        if registry_end and boundary and boundary > registry_end:
            boundary = registry_end
        per_family[curve_id] = boundary
    present = [value for value in per_family.values() if value]
    earliest = min(present) if present else None
    return {
        "last": earliest,
        "per_family": per_family,
        "per_family_gap": per_family_gap,
        "global_last": connection.execute("SELECT max(trade_date) FROM benchmark_curves").fetchone()[0],
        "lagging_families": sorted(
            curve_id for curve_id, boundary in per_family.items()
            if boundary and earliest and boundary < earliest
        ),
    }


def _control_day(connection: sqlite3.Connection, start: str) -> str | None:
    """Latest stored date before ``start`` that has at least one node for every family."""
    families = [row[0] for row in connection.execute("SELECT DISTINCT curve_id FROM curve_registry ORDER BY curve_id")]
    if not families:
        return None
    placeholders = ",".join("?" for _ in families)
    row = connection.execute(
        f"SELECT trade_date FROM benchmark_curves WHERE trade_date < ? GROUP BY trade_date "
        f"HAVING COUNT(DISTINCT curve_id) = ? ORDER BY trade_date DESC LIMIT 1",
        (start, len(families)),
    ).fetchone()
    return row[0] if row else None


def sync_curves(connection: sqlite3.Connection, *, start: str | None = None, end: str | None = None,
                provider: ChinaBondProvider | None = None, today: date | None = None) -> dict:
    """Fetch and write curves for ``start..end`` (defaults to the last 31 days up to today).

    Refuses to write anything when the positive control fails, so a drifting source can
    never silently replace verified nodes.
    """
    rows = _registry_rows(connection)
    if not rows:
        raise CurveSyncError("本地没有已登记的曲线家族，无法同步")
    today = today or date.today()
    end = end or today.isoformat()
    try:
        date.fromisoformat(end)
    except ValueError as exc:
        raise CurveSyncError("start/end 必须是 YYYY-MM-DD") from exc
    coverage = stored_coverage(connection)
    if start is None:
        # Continue from the day after the earliest family's continuous coverage boundary,
        # never from the global max date; an explicit start is still honored for backfill.
        if coverage["last"]:
            next_day = (date.fromisoformat(coverage["last"]) + timedelta(days=1)).isoformat()
            start = next_day
        else:
            start = (date.fromisoformat(end) - timedelta(days=min(30, MAX_SYNC_DAYS - 1))).isoformat()
    try:
        date.fromisoformat(start)
    except ValueError as exc:
        raise CurveSyncError("start/end 必须是 YYYY-MM-DD") from exc
    if start > end:
        raise CurveSyncError("start 不能晚于 end（已覆盖到 " + str(coverage["last"]) + "）"
                             if coverage["last"] else "start 不能晚于 end")
    if (date.fromisoformat(end) - date.fromisoformat(start)).days + 1 > MAX_SYNC_DAYS:
        raise CurveSyncError(f"单次同步区间不得超过 {MAX_SYNC_DAYS} 天，请分批执行")

    control_day = _control_day(connection, start)
    baseline = _baseline(connection, control_day)
    if not control_day or not baseline:
        raise CurveSyncError("本地缺少可用于正控的历史曲线节点，无法安全同步")

    provider = provider or ChinaBondProvider()
    provider.registry = rows
    provider.baseline = baseline
    provider.control_day = control_day
    try:
        batch: NormalizedBatch = provider.fetch({"start": start, "end": end})
    except Exception as exc:
        raise CurveSyncError(f"{type(exc).__name__}: {exc}") from exc

    # Every family must have returned compatible rows for the same shared coverage window;
    # an all-empty or partially-empty batch never advances coverage.
    family_days: dict[str, set[str]] = {row["curve_id"]: set() for row in rows}
    family_tenors: dict[str, set[float]] = {row["curve_id"]: set() for row in rows}
    for row in batch.benchmark_curves:
        if row.get("curve_id") in family_days:
            family_days[row["curve_id"]].add(row.get("trade_date"))
            family_tenors[row["curve_id"]].add(round(float(row.get("tenor_years")), 2))
    empty_families = [curve_id for curve_id, days in family_days.items() if not days]
    if empty_families:
        raise CurveSyncError(f"曲线同步返回空节点：{empty_families[:5]}")
    missing_tenor_families = [
        table_row["curve_id"] for table_row in rows
        if set(round(float(t), 2) for t in (table_row.get("tenors") or [])) - family_tenors[table_row["curve_id"]]
    ]
    if missing_tenor_families:
        raise CurveSyncError(f"曲线同步缺少登记期限节点：{missing_tenor_families[:5]}")
    written = {"benchmark_curves": 0, "curve_registry": 0}
    try:
        connection.execute("BEGIN IMMEDIATE")
        for row in batch.benchmark_curves:
            curve = connection.execute(
                "SELECT 1 FROM curve_registry WHERE curve_id=?", (row["curve_id"],)
            ).fetchone()
            if curve is None:
                continue
            try:
                connection.execute(
                    "INSERT INTO benchmark_curves(curve_id,trade_date,tenor_years,yield_pct,source_json) "
                    "VALUES(?,?,?,?,?)",
                    (row["curve_id"], row["trade_date"], row["tenor_years"], row["yield_pct"],
                     json.dumps({"source": "中债官网"}, ensure_ascii=False)),
                )
                written["benchmark_curves"] += 1
            except sqlite3.IntegrityError:
                existing = connection.execute(
                    "SELECT yield_pct FROM benchmark_curves WHERE curve_id=? AND trade_date=? AND tenor_years=?",
                    (row["curve_id"], row["trade_date"], row["tenor_years"]),
                ).fetchone()
                if existing is None:
                    raise
                if abs(float(existing[0]) - float(row["yield_pct"])) > 1e-9:
                    # A published node changed: refuse the whole sync rather than rewrite
                    # history with a value that disagrees with what the dashboard published.
                    raise CurveSyncError(
                        f"{row['curve_id']} {row['trade_date']} {row['tenor_years']} 官方值与本地已存节点冲突"
                    )
        for row in batch.curve_registry:
            existing = connection.execute(
                "SELECT coverage_end FROM curve_registry WHERE curve_id=?", (row["curve_id"],)
            ).fetchone()
            if existing is None:
                continue
            end_value = row.get("coverage_end")
            if existing[0] and (not end_value or existing[0] > end_value):
                end_value = existing[0]
            updated = connection.execute(
                "UPDATE curve_registry SET coverage_end=?, tenors_json=?, updated_at=datetime('now') "
                "WHERE curve_id=?",
                (end_value, row["tenors_json"], row["curve_id"]),
            ).rowcount
            written["curve_registry"] += updated
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return {
        "start": start, "end": end, "control_day": control_day,
        "windows": len(split_windows(start, end)),
        "families": len(rows), "written": written,
        "lagging_families": coverage["lagging_families"],
    }
