from __future__ import annotations

import inspect
from sqlite3 import Connection

from fastapi import APIRouter, BackgroundTasks, Depends, Request

from backend.app.db.connection import SCHEMA_VERSION
from backend.app.dependencies import database
from backend.app.services.observatory_query import get_meta


router = APIRouter(prefix="/api")
TABLES = ("bonds", "dm_trades", "dm_valuations", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding", "market_calendar", "curve_registry", "benchmark_curves", "schema_meta", "import_plans", "import_plan_items")


@router.get("/health")
def health(request: Request, connection: Connection = Depends(database)):
    count = connection.execute("SELECT count(*) FROM bonds").fetchone()[0]
    end = connection.execute("SELECT max(trade_date) FROM market_calendar").fetchone()[0]
    return {"status": "ok", "schema_version": SCHEMA_VERSION, "db_path": str(request.app.state.db_path), "bond_count": count, "calendar_end": end}


@router.get("/settings/status")
def settings_status(request: Request, connection: Connection = Depends(database)):
    path = request.app.state.db_path
    from backend.app.services import balance_units
    unit = balance_units.unit_version(connection)
    return {
        "executor_owner": bool(getattr(request.app.state, "executor_owner", False)),
        "balance_unit_version": unit,
        "balance_unit_warning": balance_units.unit_warning(unit),
        "db_path": str(path), "dbPath": str(path), "fileBytes": path.stat().st_size,
        "schemaVersion": SCHEMA_VERSION, "schema_version": SCHEMA_VERSION,
        "calendarEnd": connection.execute("SELECT max(trade_date) FROM market_calendar").fetchone()[0],
        "calendar_end": connection.execute("SELECT max(trade_date) FROM market_calendar").fetchone()[0],
        "tableCounts": {table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in TABLES},
    }


async def _close(callback):
    if callback is None:
        return
    result = callback()
    if inspect.isawaitable(result):
        await result


@router.post("/shutdown")
def shutdown(request: Request, background: BackgroundTasks, connection: Connection = Depends(database)):
    connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    background.add_task(_close, request.app.state.on_shutdown)
    return {"status": "shutting_down"}
