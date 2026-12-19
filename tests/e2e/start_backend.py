from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.db.bootstrap import bootstrap_cold_start
from backend.app.services import balance_units
from backend.app.services.package_io import export_package
from backend.sidecar_entry import main


GOLDEN = ROOT / "backend" / "resources" / "golden_observatory.sqlite"
TMP = ROOT / ".tmp"


def make_fixtures():
    data = TMP / "e2e-data"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(parents=True)
    # The E2E work database is a confirmed frozen copy whose legacy 亿元 balances are
    # converted once at first app open. Build package fixtures from an identically
    # converted source copy so only the intended valuation mutations show up as conflicts
    # (and so package unit metadata matches the running database).
    converted_dir = TMP / "e2e-source"
    shutil.rmtree(converted_dir, ignore_errors=True)
    source_copy = bootstrap_cold_start(converted_dir)
    balance_units.maybe_convert_frozen_copy(source_copy)
    blocked = TMP / "e2e-blocked.sqlite"
    export_package(source_copy, "sqlite", ["149975.SZ"], False, blocked)
    with sqlite3.connect(blocked) as connection:
        connection.execute("UPDATE bonds SET bond_code='E2E900001.SZ'")
        for table in ("dm_valuations", "dm_trades", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding"):
            connection.execute(f"DELETE FROM {table}")
    conflict = TMP / "e2e-conflicts.sqlite"
    export_package(source_copy, "sqlite", ["102682614.IB"], False, conflict)
    with sqlite3.connect(conflict) as connection:
        rows = connection.execute("SELECT bond_code,trade_date,clean_price FROM dm_valuations ORDER BY trade_date LIMIT 68").fetchall()
        for code, day, price in rows:
            connection.execute("UPDATE dm_valuations SET clean_price=? WHERE bond_code=? AND trade_date=?", ((price or 99) + 0.01, code, day))
        row = list(connection.execute("SELECT * FROM dm_valuations ORDER BY trade_date DESC LIMIT 1").fetchone())
        row[1] = "2027-03-01"
        connection.execute("INSERT INTO dm_valuations VALUES(?,?,?,?,?,?,?,?,?,?)", row)


def verify_fixtures():
    # End-to-end fixtures must carry the exact samples the specs assert on;
    # check the produced packages themselves so a silent export drift fails
    # fast instead of passing on an empty/stale screen. The bundled golden
    # fixture is only ever opened read-only.
    blocked = TMP / "e2e-blocked.sqlite"
    conn = sqlite3.connect(f"file:{blocked}?mode=ro", uri=True)
    assert conn.execute("SELECT bond_code FROM bonds").fetchall() == [("E2E900001.SZ",)]
    for table in ("dm_valuations", "dm_trades", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding"):
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table
    conn.close()

    conflict = TMP / "e2e-conflicts.sqlite"
    golden_uri = f"file:{GOLDEN.resolve()}?mode=ro"
    probe = sqlite3.connect(f"file:{conflict}?mode=ro", uri=True)
    probe.execute(f"ATTACH DATABASE '{golden_uri}' AS golden")
    total = probe.execute(
        "SELECT count(*) FROM dm_valuations WHERE bond_code='102682614.IB'").fetchone()[0]
    golden_total = probe.execute(
        "SELECT count(*) FROM golden.dm_valuations WHERE bond_code='102682614.IB'").fetchone()[0]
    # Export carries the bond's full source rows, then exactly 68 mutated
    # prices plus exactly 1 appended row (2027-03-01).
    assert total == golden_total + 1, (total, golden_total)
    mutated = probe.execute(
        "SELECT count(*) FROM dm_valuations c "
        "JOIN golden.dm_valuations g ON g.bond_code=c.bond_code AND g.trade_date=c.trade_date "
        "WHERE c.bond_code='102682614.IB' AND abs(c.clean_price - ((g.clean_price IS NULL) * 0 + coalesce(g.clean_price, 99) + 0.01)) < 1e-9 "
        "AND abs(coalesce(c.clean_price, -1) - coalesce(g.clean_price, -2)) > 1e-9"
    ).fetchone()[0]
    unchanged_joined = probe.execute(
        "SELECT count(*) FROM dm_valuations c "
        "JOIN golden.dm_valuations g ON g.bond_code=c.bond_code AND g.trade_date=c.trade_date "
        "WHERE c.bond_code='102682614.IB'"
    ).fetchone()[0]
    assert unchanged_joined == golden_total, (unchanged_joined, golden_total)
    assert mutated == 68, mutated
    appended = probe.execute(
        "SELECT count(*) FROM dm_valuations c LEFT JOIN golden.dm_valuations g "
        "ON g.bond_code=c.bond_code AND g.trade_date=c.trade_date "
        "WHERE c.bond_code='102682614.IB' AND g.bond_code IS NULL"
    ).fetchone()[0]
    assert appended == 1, appended
    assert probe.execute(
        "SELECT count(*) FROM dm_valuations WHERE bond_code='102682614.IB' AND trade_date='2027-03-01'"
    ).fetchone()[0] == 1
    probe.close()

    golden = sqlite3.connect(golden_uri, uri=True)
    assert golden.execute("SELECT count(*) FROM dm_valuations WHERE bond_code='232680045.IB'").fetchone()[0] == 27
    rows = golden.execute(
        "SELECT trade_date FROM wind_interbank_daily WHERE bond_code='232680045.IB' AND fetch_status='NO_TRADE' ORDER BY trade_date"
    ).fetchall()
    assert [r[0] for r in rows] == ["2026-01-04", "2026-01-05", "2026-01-06"]
    # Exercise-balance sample used by backend/E2E assertions.
    assert golden.execute("SELECT count(*) FROM bonds WHERE bond_code='149358.SZ'").fetchone()[0] == 1
    # The frozen golden fixture stores the legacy raw 亿元 magnitude under outstanding_wan;
    # production Wind collection now converts to 万元 (66,766.1) via wind_base.
    assert golden.execute(
        "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code='149358.SZ' AND trade_date='2026-11-26'"
    ).fetchone()[0] == 6.67661
    golden.close()


if __name__ == "__main__":
    # The offline fake source is opt-in via BOND_OBS_OFFLINE_SOURCE (set by the
    # Playwright webServer env). Default stays unset so a manual run uses the real provider.

    make_fixtures()
    verify_fixtures()
    stress = os.environ.get("BOND_OBS_E2E_STRESS_DB")
    if stress:
        shutil.copy2(stress, TMP / "e2e-data" / "observatory_v2.sqlite")
    raise SystemExit(main())
