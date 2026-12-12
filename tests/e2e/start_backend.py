from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.services.package_io import export_package
from backend.sidecar_entry import main


GOLDEN = ROOT / "backend" / "resources" / "golden_observatory.sqlite"
TMP = ROOT / ".tmp"


def make_fixtures():
    data = TMP / "e2e-data"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(parents=True)
    blocked = TMP / "e2e-blocked.sqlite"
    export_package(GOLDEN, "sqlite", ["149975.SZ"], False, blocked)
    with sqlite3.connect(blocked) as connection:
        connection.execute("UPDATE bonds SET bond_code='E2E900001.SZ'")
        for table in ("dm_valuations", "dm_trades", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding"):
            connection.execute(f"DELETE FROM {table}")
    conflict = TMP / "e2e-conflicts.sqlite"
    export_package(GOLDEN, "sqlite", ["102682614.IB"], False, conflict)
    with sqlite3.connect(conflict) as connection:
        rows = connection.execute("SELECT bond_code,trade_date,clean_price FROM dm_valuations ORDER BY trade_date LIMIT 68").fetchall()
        for code, day, price in rows:
            connection.execute("UPDATE dm_valuations SET clean_price=? WHERE bond_code=? AND trade_date=?", ((price or 99) + 0.01, code, day))
        row = list(connection.execute("SELECT * FROM dm_valuations ORDER BY trade_date DESC LIMIT 1").fetchone())
        row[1] = "2027-03-01"
        connection.execute("INSERT INTO dm_valuations VALUES(?,?,?,?,?,?,?,?,?,?)", row)


if __name__ == "__main__":
    make_fixtures()
    stress = os.environ.get("BOND_OBS_E2E_STRESS_DB")
    if stress:
        shutil.copy2(stress, TMP / "e2e-data" / "observatory_v2.sqlite")
    raise SystemExit(main())
