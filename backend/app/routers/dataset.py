from __future__ import annotations

import csv
import io
import re
from datetime import date
from sqlite3 import Connection
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from backend.app.dependencies import database
from backend.app.services.observatory_query import invalidate_basket_cache, query_basket


router = APIRouter(prefix="/api/dataset")
BOND_TABLES = {"bonds", "dm_valuations", "dm_trades", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding"}
PUBLIC_TABLES = {"market_calendar", "curve_registry", "benchmark_curves"}
DATE_TABLES = BOND_TABLES - {"bonds"}
FORMULA = re.compile(r"^[=+\-@\t\r]")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _table(name: str, allowed: set[str]):
    if name not in allowed:
        raise HTTPException(400, "Table is not in the read-only business whitelist")
    return name


def _iso_date(value: str | None, label: str) -> date:
    """Parse a strict ``YYYY-MM-DD`` range bound, rejecting timestamps."""
    if value is None or not ISO_DATE.fullmatch(value.strip()):
        raise HTTPException(400, f"{label} must be a YYYY-MM-DD date")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise HTTPException(400, f"{label} is not a valid calendar date: {value}") from exc


def _rows(connection: Connection, sql: str, values: list, page: int, page_size: int, order: str):
    total = connection.execute(f"SELECT count(*) FROM ({sql})", values).fetchone()[0]
    rows = connection.execute(f"SELECT * FROM ({sql}) {order} LIMIT ? OFFSET ?", [*values, page_size, (page - 1) * page_size]).fetchall()
    return {"total": total, "page": page, "page_size": page_size, "items": [dict(row) for row in rows]}


@router.get("/bonds")
def bonds(q: str = "", market: str = "", coverage: str = "", page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), connection: Connection = Depends(database)):
    return query_basket(connection, {"search": q, "market": market or None, "coverage_filter": coverage or None, "page": page, "page_size": page_size, "sort_metric": "code", "sort_dir": "asc"})


@router.get("/bonds/{bond_code}/export.csv")
def export_csv(bond_code: str, table: str, start: str = "", end: str = "", connection: Connection = Depends(database)):
    table = _table(table, BOND_TABLES)
    values = [bond_code]
    where = "bond_code=?"
    if table != "bonds" and start:
        where += " AND trade_date>=?"
        values.append(start)
    if table != "bonds" and end:
        where += " AND trade_date<=?"
        values.append(end)
    cursor = connection.execute(f"SELECT * FROM {table} WHERE {where}", values)
    columns = [item[0] for item in cursor.description]
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output)
    writer.writerow(columns)
    for row in cursor:
        writer.writerow(["'" + value if isinstance(value, str) and FORMULA.match(value) else value for value in row])
    filename = re.sub(r"[^A-Za-z0-9_.-]", "_", f"{bond_code}-{table}.csv")
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/bonds/{bond_code}/{table}")
def bond_table(bond_code: str, table: str, start: str = "", end: str = "", page: int = Query(1, ge=1), page_size: int = Query(100, ge=1, le=500), connection: Connection = Depends(database)):
    table = _table(table, BOND_TABLES)
    values = [bond_code]
    where = "bond_code=?"
    if table != "bonds" and start:
        where += " AND trade_date>=?"
        values.append(start)
    if table != "bonds" and end:
        where += " AND trade_date<=?"
        values.append(end)
    order = "ORDER BY bond_code" if table == "bonds" else "ORDER BY bond_code,trade_date"
    if table == "dm_trades":
        order += ",trade_time,dedup_hash"
    return _rows(connection, f"SELECT * FROM {table} WHERE {where}", values, page, page_size, order)


@router.get("/public/{table}")
def public_table(table: str, start: str = "", end: str = "", market: str = "", curve_id: str = "", page: int = Query(1, ge=1), page_size: int = Query(100, ge=1, le=500), connection: Connection = Depends(database)):
    table = _table(table, PUBLIC_TABLES)
    clauses, values = [], []
    if table != "curve_registry" and start:
        clauses.append("trade_date>=?")
        values.append(start)
    if table != "curve_registry" and end:
        clauses.append("trade_date<=?")
        values.append(end)
    if table == "market_calendar" and market:
        clauses.append("market=?")
        values.append(market)
    if table == "benchmark_curves" and curve_id:
        clauses.append("curve_id=?")
        values.append(curve_id)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    order = {"market_calendar": "ORDER BY market,trade_date", "curve_registry": "ORDER BY family", "benchmark_curves": "ORDER BY curve_id,trade_date,tenor_years"}[table]
    return _rows(connection, f"SELECT * FROM {table}{where}", values, page, page_size, order)


class DeleteRequest(BaseModel):
    bond_codes: list[str] = Field(min_length=1, max_length=1000)
    # ``mode`` is deliberately required: a missing mode must never degrade
    # into an implicit bulk deletion of whole bonds.
    mode: Literal["bond", "date_range"]
    start: str | None = None
    end: str | None = None

    @field_validator("bond_codes")
    @classmethod
    def _non_blank_codes(cls, value: list[str]) -> list[str]:
        codes = [code.strip() for code in value if code and code.strip()]
        if not codes:
            raise ValueError("bond_codes must contain at least one non-empty code")
        return codes


@router.post("/delete")
def delete(payload: DeleteRequest, request: Request, connection: Connection = Depends(database)):
    codes = list(dict.fromkeys(payload.bond_codes))
    placeholders = ",".join("?" for _ in codes)
    start = end = None
    if payload.mode == "date_range":
        start = _iso_date(payload.start, "start")
        end = _iso_date(payload.end, "end")
        if start > end:
            raise HTTPException(400, "A valid start and end are required for date_range deletion")
    # In bond mode any start/end values are ignored on purpose: existing
    # clients send the date filter along with mode="bond", and an explicit
    # whole-bond deletion must not silently become a range deletion.
    deleted = {table: 0 for table in BOND_TABLES}
    try:
        # Immediate transaction so a concurrent writer cannot interleave the
        # counted rows with the deletion.
        connection.execute("BEGIN IMMEDIATE")
        if payload.mode == "bond":
            for table in DATE_TABLES:
                deleted[table] = connection.execute(f"SELECT count(*) FROM {table} WHERE bond_code IN ({placeholders})", codes).fetchone()[0]
            deleted["bonds"] = connection.execute(f"DELETE FROM bonds WHERE bond_code IN ({placeholders})", codes).rowcount
        else:
            for table in DATE_TABLES:
                deleted[table] = connection.execute(
                    f"DELETE FROM {table} WHERE bond_code IN ({placeholders}) AND trade_date BETWEEN ? AND ?",
                    [*codes, start.isoformat(), end.isoformat()],
                ).rowcount
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    # Dataset mutations invalidate the observatory meta cache and every cached
    # range aggregate built from the deleted rows.
    request.app.state.meta_cache = None
    invalidate_basket_cache()
    return {"status": "ok", "mode": payload.mode, "deleted_rows": deleted}
