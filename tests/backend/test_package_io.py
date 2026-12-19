from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from backend.app.db.connection import init_database
from backend.app.main import create_app
from backend.app.services.package_io import commit_package, export_package, preview_package
from tests.backend.conftest import GOLDEN, TOKEN


BUSINESS = ("bonds", "dm_trades", "dm_valuations", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding", "market_calendar", "curve_registry", "benchmark_curves")
KEYS = {
    "bonds": "bond_code", "dm_trades": "dedup_hash", "dm_valuations": "bond_code,trade_date",
    "wind_interbank_daily": "bond_code,trade_date", "dm_exchange_daily": "bond_code,trade_date",
    "historical_outstanding": "bond_code,trade_date", "market_calendar": "market,trade_date",
    "curve_registry": "curve_id", "benchmark_curves": "curve_id,trade_date,tenor_years",
}


def _rows(path, table):
    with sqlite3.connect(path) as connection:
        return connection.execute(f"SELECT * FROM {table} ORDER BY {KEYS[table]}").fetchall()


def _client(path):
    return TestClient(create_app(db_path=path, local_token=TOKEN))


def _auth():
    return {"X-Local-Token": TOKEN, "Origin": "tauri://localhost"}


def test_roundtrip_sqlite_package_exact_restore(tmp_path):
    package = tmp_path / "all.sqlite"
    export_package(GOLDEN, "sqlite", None, True, package)
    with sqlite3.connect(package) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "import_plans" not in tables and "import_plan_items" not in tables
        assert set(BUSINESS) <= tables
    target = tmp_path / "target.sqlite"
    init_database(target)
    # Full golden restore is a backup-restore path: ordinary preview still
    # blocks the 3 DM-less bonds (see test_full_snapshot_metadata_...), while
    # the lossless restore must bypass that gate explicitly.
    preview = preview_package(target, package, "sqlite", restore_backup=True)
    assert preview["blocked_new_bonds"] == []
    commit_package(target, preview["preview_token"])
    for table in BUSINESS:
        assert _rows(target, table) == _rows(GOLDEN, table), table


def test_roundtrip_xlsx_package_with_formula_escape(tmp_path):
    code = "148775.SZ"
    source = tmp_path / "source.sqlite"
    shutil.copy2(GOLDEN, source)
    with sqlite3.connect(source) as connection:
        connection.execute("UPDATE bonds SET short_name='=SUM(A1)',issuer='+86' WHERE bond_code=?", (code,))
    package = tmp_path / "formula.xlsx"
    export_package(source, "xlsx", [code], True, package)
    workbook = openpyxl.load_workbook(package, read_only=True, data_only=False)
    sheet = workbook["bonds"]
    rows = list(sheet.iter_rows(values_only=True))
    headers = rows[0]
    assert rows[1][headers.index("short_name")] == "'=SUM(A1)"
    assert rows[1][headers.index("issuer")] == "'+86"
    workbook.close()
    target = tmp_path / "target.xlsx.sqlite"
    init_database(target)
    preview = preview_package(target, package, "xlsx")
    commit_package(target, preview["preview_token"])
    with sqlite3.connect(target) as connection:
        restored = connection.execute("SELECT short_name,issuer FROM bonds WHERE bond_code=?", (code,)).fetchone()
    assert restored == ("=SUM(A1)", "+86")
    for table in BUSINESS:
        if table in ("bonds", "dm_trades", "dm_valuations", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding"):
            with sqlite3.connect(source) as connection:
                expected = connection.execute(f"SELECT * FROM {table} WHERE bond_code=? ORDER BY {KEYS[table]}", (code,)).fetchall()
            assert _rows(target, table) == expected
        else:
            assert _rows(target, table) == _rows(source, table)


def _one_bond_package(tmp_path, code="149975.SZ"):
    package = tmp_path / "one.sqlite"
    export_package(GOLDEN, "sqlite", [code], False, package)
    return package


def test_import_new_bond_missing_dm_is_blocked(tmp_path):
    package = _one_bond_package(tmp_path)
    with sqlite3.connect(package) as connection:
        connection.execute("DELETE FROM dm_valuations")
        connection.execute("DELETE FROM dm_trades")
    target = tmp_path / "blocked.sqlite"
    init_database(target)
    preview = preview_package(target, package, "sqlite")
    assert preview["blocked_new_bonds"][0]["bondCode"] == "149975.SZ"
    assert "DM" in preview["blocked_new_bonds"][0]["reason"]
    assert preview["appendable_count"] == 0
    commit_package(target, preview["preview_token"])
    with sqlite3.connect(target) as connection:
        assert connection.execute("SELECT count(*) FROM bonds").fetchone()[0] == 0


def test_import_new_bond_with_dm_without_wind_succeeds(tmp_path):
    package = _one_bond_package(tmp_path, "102682614.IB")
    with sqlite3.connect(package) as connection:
        connection.execute("DELETE FROM wind_interbank_daily")
        connection.execute("DELETE FROM historical_outstanding")
    target = tmp_path / "allowed.sqlite"
    init_database(target)
    preview = preview_package(target, package, "sqlite")
    assert preview["blocked_new_bonds"] == []
    result = commit_package(target, preview["preview_token"])
    assert result["inserted_by_table"]["bonds"] == 1
    with sqlite3.connect(target) as connection:
        assert connection.execute("SELECT count(*) FROM dm_valuations").fetchone()[0] > 0
        assert connection.execute("SELECT count(*) FROM wind_interbank_daily").fetchone()[0] == 0


def test_import_existing_bond_appends_missing_dates_only(tmp_path):
    target = tmp_path / "existing.sqlite"
    shutil.copy2(GOLDEN, target)
    package = _one_bond_package(tmp_path, "102682614.IB")
    with sqlite3.connect(package) as connection:
        rows = connection.execute("SELECT * FROM dm_valuations ORDER BY trade_date LIMIT 5").fetchall()
        connection.execute("DELETE FROM dm_valuations")
        for index, row in enumerate(rows):
            values = list(row)
            values[1] = f"2027-02-{index + 1:02d}"
            connection.execute("INSERT INTO dm_valuations VALUES(?,?,?,?,?,?,?,?,?,?)", values)
    with sqlite3.connect(target) as connection:
        before = connection.execute("SELECT count(*) FROM dm_valuations WHERE bond_code='102682614.IB'").fetchone()[0]
    preview = preview_package(target, package, "sqlite")
    assert preview["total_conflicts"] == 0
    assert preview["appendable_by_table"]["dm_valuations"] == 5
    commit_package(target, preview["preview_token"])
    with sqlite3.connect(target) as connection:
        assert connection.execute("SELECT count(*) FROM dm_valuations WHERE bond_code='102682614.IB'").fetchone()[0] == before + 5


def test_import_68_conflicts_truncated_to_50_and_no_overwrite(tmp_path):
    target = tmp_path / "conflicts.sqlite"
    shutil.copy2(GOLDEN, target)
    package = _one_bond_package(tmp_path, "102682614.IB")
    with sqlite3.connect(package) as connection:
        rows = connection.execute("SELECT bond_code,trade_date,clean_price FROM dm_valuations ORDER BY trade_date LIMIT 68").fetchall()
        assert len(rows) == 68
        for code, day, price in rows:
            connection.execute("UPDATE dm_valuations SET clean_price=? WHERE bond_code=? AND trade_date=?", ((price or 99) + 0.01, code, day))
    before = _rows(target, "dm_valuations")
    with _client(target) as client:
        with package.open("rb") as stream:
            response = client.post("/api/packages/preview", headers=_auth(), files={"file": ("conflicts.sqlite", stream, "application/vnd.sqlite3")})
        assert response.status_code == 200, response.text
        preview = response.json()
        assert preview["total_conflicts"] == 68
        assert len(preview["conflicts_preview"]) == 50
        assert preview["truncated"] is True
        response = client.post("/api/packages/commit", headers=_auth(), json={"preview_token": preview["preview_token"]})
        assert response.status_code == 200, response.text
    assert _rows(target, "dm_valuations") == before


def test_import_rejects_oversize_and_bad_magic(tmp_path):
    target = tmp_path / "validation.sqlite"
    shutil.copy2(GOLDEN, target)
    bad = tmp_path / "bad.sqlite"
    bad.write_bytes(b"not sqlite" * 10)
    wrong = _one_bond_package(tmp_path, "149975.SZ")
    with sqlite3.connect(wrong) as connection:
        connection.execute("UPDATE schema_meta SET value='3' WHERE key='schema_version'")
    oversized = tmp_path / "large.xlsx"
    with oversized.open("wb") as stream:
        stream.truncate(50 * 1024 * 1024 + 1)
    with _client(target) as client:
        for path, status in ((bad, 400), (wrong, 400), (oversized, 413)):
            with path.open("rb") as stream:
                response = client.post("/api/packages/preview", headers=_auth(), files={"file": (path.name, stream)})
            assert response.status_code == status, response.text
        response = client.post("/api/packages/export", headers=_auth(), json={"format": "sqlite", "bond_codes": ["149975.SZ"], "include_public": True})
        assert response.status_code == 200
        assert response.content.startswith(b"SQLite format 3\x00")


def test_xlsx_export_bilingual_headers_dictionary_and_roundtrip(tmp_path):
    code = "148775.SZ"
    # Multi-sheet subset + bilingual header + dictionary sheet
    package = tmp_path / "bilingual.xlsx"
    export_package(
        GOLDEN,
        "xlsx",
        [code],
        False,
        package,
        tables=["bonds", "dm_valuations"],
        chinese_headers=True,
        include_dictionary=True,
    )
    workbook = openpyxl.load_workbook(package, read_only=True, data_only=True)
    assert set(workbook.sheetnames) == {"schema_meta", "字段字典", "债券基本要素", "DM 每日估值"}
    bonds_rows = list(workbook["债券基本要素"].iter_rows(values_only=True))
    assert bonds_rows[0][0] == "券码"
    assert bonds_rows[1][0] == "bond_code"
    assert bonds_rows[2][0] == code
    dict_rows = list(workbook["字段字典"].iter_rows(values_only=True))
    assert dict_rows[0][0] == "表英文名"
    assert any(row[0] == "dm_valuations" and row[3] == "clean_price" and row[5] == "元" for row in dict_rows[1:])
    workbook.close()

    # Re-importing the bilingual workbook with the dictionary sheet must skip row 2 and ignore 字段字典.
    target = tmp_path / "target_bilingual.sqlite"
    init_database(target)
    preview = preview_package(target, package, "xlsx")
    assert preview["blocked_new_bonds"] == []
    commit_package(target, preview["preview_token"])
    with sqlite3.connect(target) as connection:
        assert connection.execute("SELECT COUNT(*) FROM bonds WHERE bond_code=?", (code,)).fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM dm_valuations WHERE bond_code=?", (code,)).fetchone()[0] > 0
