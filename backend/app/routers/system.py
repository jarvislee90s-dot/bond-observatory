from __future__ import annotations

import inspect
import json
import shutil
import sys
from pathlib import Path
from sqlite3 import Connection

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

from backend.app.db.connection import SCHEMA_VERSION
from backend.app.dependencies import database
from backend.app.providers.dm_cdp import PROFILE_DIRNAME
from backend.app.services.observatory_query import get_meta


router = APIRouter(prefix="/api")
TABLES = ("bonds", "dm_trades", "dm_valuations", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding", "market_calendar", "curve_registry", "benchmark_curves", "schema_meta", "import_plans", "import_plan_items")


@router.get("/health")
def health(request: Request, connection: Connection = Depends(database)):
    count = connection.execute("SELECT count(*) FROM bonds").fetchone()[0]
    end = connection.execute("SELECT max(trade_date) FROM market_calendar").fetchone()[0]
    return {"status": "ok", "schema_version": SCHEMA_VERSION, "db_path": str(request.app.state.db_path), "bond_count": count, "calendar_end": end}


def _dir_size_bytes(directory: Path) -> int:
    if not directory.exists() or not directory.is_dir():
        return 0
    total = 0
    for entry in directory.rglob("*"):
        try:
            if not entry.is_symlink() and entry.is_file():
                total += entry.stat().st_size
        except OSError:
            continue
    return total


@router.get("/settings/status")
def settings_status(request: Request, connection: Connection = Depends(database)):
    path = Path(request.app.state.db_path)
    data_dir = path.parent
    profile_bytes = _dir_size_bytes(data_dir / PROFILE_DIRNAME)
    from backend.app.services import balance_units
    unit = balance_units.unit_version(connection)
    if getattr(sys, "frozen", False):
        mcp_command = sys.executable
        mcp_args = ["mcp"]
    else:
        mcp_command = sys.executable
        entry_script = str((Path(__file__).resolve().parents[2] / "sidecar_entry.py").resolve())
        mcp_args = [entry_script, "mcp"]
    opencode_config = {
        "mcp": {
            "bond-observatory": {
                "type": "local",
                "command": [mcp_command, *mcp_args],
                "enabled": True,
            }
        }
    }
    return {
        "executor_owner": bool(getattr(request.app.state, "executor_owner", False)),
        "balance_unit_version": unit,
        "balance_unit_warning": balance_units.unit_warning(unit),
        "db_path": str(path), "dbPath": str(path), "fileBytes": path.stat().st_size,
        "dataDir": str(data_dir), "data_dir": str(data_dir),
        "profileBytes": profile_bytes, "profile_bytes": profile_bytes,
        "schemaVersion": SCHEMA_VERSION, "schema_version": SCHEMA_VERSION,
        "calendarEnd": connection.execute("SELECT max(trade_date) FROM market_calendar").fetchone()[0],
        "calendar_end": connection.execute("SELECT max(trade_date) FROM market_calendar").fetchone()[0],
        "tableCounts": {table: connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in TABLES},
        "mcp": {
            "command": mcp_command,
            "args": mcp_args,
            "dbPath": str(path),
            "opencodeSnippet": json.dumps(opencode_config, ensure_ascii=False, indent=2),
        },
    }


@router.post("/settings/storage/clear-browser-cache")
def clear_browser_cache(request: Request):
    from backend.app.routers.import_routes import is_auth_browser_active

    if is_auth_browser_active():
        raise HTTPException(
            status_code=409,
            detail="DM 人工验证窗口正在运行，请先完成或取消验证后再清理浏览器缓存",
        )
    data_dir = Path(request.app.state.db_path).parent
    profile_dir = data_dir / PROFILE_DIRNAME
    cleared_bytes = _dir_size_bytes(profile_dir)
    if profile_dir.exists():
        shutil.rmtree(profile_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)
    return {"cleared_bytes": cleared_bytes}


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
