#!/usr/bin/env python3
"""Dry-run / opt-in reconciliation and migration for legacy Wind balances.

The corrected providers multiply ``b_info_outstandingbalance`` (亿元) by 10000 once at
ingestion.  Older databases and the frozen golden sample can mix legacy rows, correctly
converted rows and non-Wind rows, and a source label alone cannot tell them apart (a new
correct row and a legacy row both say ``Wind Excel``).

The reconciliation rules live in :mod:`backend.app.services.balance_units`:
  * rows whose code/date/value/label/timestamp match the frozen golden sample are legacy;
  * pre-cutover provider timestamps (before 2026-12-16T00:00:00Z) are legacy;
  * cutover-or-later rows, explicitly converted labels, DM/template/package rows are
    current 万元 and are never scaled;
  * rows with insufficient evidence stay pending (listed, not scaled, excluded from exact
    turnover denominators).

The script refuses the bundled golden fixture (including path aliases and hard links),
defaults to dry-run, re-checks the decision under ``BEGIN IMMEDIATE``, and records a marker
in ``schema_meta`` so a second apply cannot scale anything again.  Do not run this against
the real user database without explicit approval and a verified backup.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.services import balance_units  # noqa: E402


def _refuse_golden_path(path: Path) -> None:
    target = Path(path).expanduser().resolve()
    candidates = [ROOT / "backend" / "resources" / "golden_observatory.sqlite"]
    try:
        from backend.app.paths import resolve_resource_path
        candidates.append(Path(resolve_resource_path("golden_observatory.sqlite")))
    except Exception:
        pass
    for candidate in candidates:
        resolved = candidate.expanduser().resolve()
        if target == resolved:
            raise SystemExit("refusing to modify the protected bundled golden fixture without separate approval")
        try:
            if target.exists() and resolved.exists() and os.path.samefile(target, resolved):
                raise SystemExit("refusing to modify the protected bundled golden fixture (path alias)")
        except OSError:
            continue


def _rows(connection: sqlite3.Connection) -> list[dict]:
    columns = ("bond_code", "trade_date", "outstanding_wan", "is_approx", "source_label", "imported_at")
    return [dict(zip(columns, row)) for row in connection.execute(
        "SELECT bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at "
        "FROM historical_outstanding ORDER BY bond_code,trade_date"
    )]


def inspect(connection: sqlite3.Connection) -> dict:
    rows = _rows(connection)
    golden = balance_units.golden_identities()
    sources: dict[tuple[str, int], dict] = {}
    pending_rows, planned_rows, skipped = [], [], []
    for row in rows:
        decision = balance_units.classify_row(row, golden=golden)
        key = (str(row["source_label"] or ""), int(row["is_approx"] or 0))
        bucket = sources.setdefault(key, {
            "source_label": key[0], "is_approx": key[1], "rows": 0,
            "min_wan": row["outstanding_wan"], "max_wan": row["outstanding_wan"],
            "scale_rows": 0, "current_rows": 0, "other_rows": 0, "pending_rows": 0,
        })
        bucket["rows"] += 1
        bucket["min_wan"] = min(bucket["min_wan"], row["outstanding_wan"])
        bucket["max_wan"] = max(bucket["max_wan"], row["outstanding_wan"])
        action = decision["action"]
        bucket[f"{action}_rows" if action != "current" else "current_rows"] += 1
        if action == "scale":
            planned_rows.append({**row, "reason": decision["reason"]})
        elif action == "pending":
            pending_rows.append({**row, "reason": decision["reason"]})
        else:
            skipped.append({"bond_code": row["bond_code"], "trade_date": row["trade_date"],
                            "reason": decision["reason"]})
    return {
        "sources": list(sources.values()),
        "planned_rows": planned_rows,
        "pending_rows": pending_rows,
        "skipped_rows": skipped,
        "migration_record": balance_units.read_meta(connection, balance_units.MIGRATION_KEY),
        "unit_version": balance_units.unit_version(connection),
    }


def migrate(db_path: Path, *, apply: bool = False, sources: tuple[str, ...] | None = None) -> dict:
    path = Path(db_path).expanduser().resolve()
    _refuse_golden_path(path)
    if not path.is_file():
        raise SystemExit(f"database not found: {path}")
    connection = sqlite3.connect(path)
    try:
        report = inspect(connection)
        if report["migration_record"] is not None:
            return {"db": str(path), "applied": False, "already_migrated": True,
                    "sources": report["sources"], "pending_rows": report["pending_rows"]}
        planned = report["planned_rows"]
        # ``sources`` is retained only for backwards CLI compatibility; record identity and
        # version are the authority, never a blanket label.
        if sources is not None:
            planned = [row for row in planned if row["source_label"] in sources]
        expected = len(planned)
        base = {
            "db": str(path),
            "expected_rows": expected,
            "planned_rows": planned[:200],
            "planned_truncated": max(0, expected - 200),
            "pending_rows": report["pending_rows"],
            "pending_count": len(report["pending_rows"]),
            "skipped_count": len(report["skipped_rows"]),
            "sources": report["sources"],
        }
        if not apply:
            return {"applied": False, "dry_run": True, **base, "would_scale_rows": expected}

        connection.execute("BEGIN IMMEDIATE")
        try:
            # Reconcile again under the write lock so the checklist and the applied rows
            # use the exact same decision and cannot drift from a concurrent writer.
            under_lock = inspect(connection)
            locked_keys = {(row["bond_code"], row["trade_date"]): row for row in under_lock["planned_rows"]}
            before = {}
            actual_rows = 0
            for item in planned:
                key = (item["bond_code"], item["trade_date"])
                if key not in locked_keys:
                    continue
                row = connection.execute(
                    "SELECT outstanding_wan,source_label FROM historical_outstanding "
                    "WHERE bond_code=? AND trade_date=?",
                    key,
                ).fetchone()
                if row is None:
                    continue
                before[f"{key[0]}|{key[1]}"] = {"before": row[0]}
                updated = connection.execute(
                    "UPDATE historical_outstanding SET outstanding_wan=outstanding_wan*10000.0, "
                    "source_label=? WHERE bond_code=? AND trade_date=? AND is_approx=0 AND source_label=? "
                    "AND imported_at=? AND source_label=?",
                    (f"{item['source_label']}{balance_units.CONVERTED_SUFFIX}", key[0], key[1],
                     item["source_label"], item["imported_at"], row[1]),
                ).rowcount
                if updated == 1:
                    actual_rows += 1
            if actual_rows != expected:
                # Nothing is committed if the checklist and the transaction disagree.
                raise RuntimeError(
                    f"reconciliation mismatch under write lock: expected {expected}, updated {actual_rows}"
                )
            for key, item in before.items():
                code, day = key.split("|", 1)
                after = connection.execute(
                    "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code=? AND trade_date=?",
                    (code, day),
                ).fetchone()
                item["after"] = after[0] if after else None
            # Evidence-insufficient rows are flagged 待核 (value unchanged) so query
            # denominators exclude them until reviewed; never scale by guessed unit.
            pending_marked = 0
            for item in under_lock["pending_rows"]:
                changed_pending = connection.execute(
                    "UPDATE historical_outstanding SET source_label=? "
                    "WHERE bond_code=? AND trade_date=? AND is_approx=0 AND source_label=?",
                    (f"{balance_units.PENDING_PREFIX}{item['source_label']}",
                     item["bond_code"], item["trade_date"], item["source_label"]),
                ).rowcount
                pending_marked += changed_pending
            balance_units.write_meta(connection, balance_units.UNIT_KEY, balance_units.UNIT_WAN)
            balance_units.write_meta(connection, balance_units.ORIGIN_KEY, "migration_script")
            balance_units.write_meta(connection, balance_units.MIGRATION_KEY, json.dumps({
                "scaled_rows": actual_rows, "source": "migration_script",
            }, ensure_ascii=False))
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        return {
            "applied": True,
            "actual_rows": actual_rows,
            "pending_marked": pending_marked,
            "before_after": before,
            **base,
        }
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    parser.add_argument("--apply", action="store_true", help="write changes (default is dry-run)")
    parser.add_argument("--source", action="append", default=None,
                        help="optional legacy source_label filter (record identity still required)")
    args = parser.parse_args()
    sources = tuple(args.source) if args.source else None
    print(json.dumps(migrate(args.db, apply=args.apply, sources=sources), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
