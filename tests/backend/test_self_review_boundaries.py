from __future__ import annotations

import csv
import io
import sqlite3

from fastapi.testclient import TestClient

from backend.app.db.connection import init_database
from backend.app.main import create_app
from backend.app.services.package_io import export_package, preview_package
from tests.backend.conftest import GOLDEN, TOKEN


def test_no_trade_dates_do_not_mask_other_uncollected_dates(client, auth):
    code = "232680045.IB"
    full = client.post("/api/observatory/selection", headers=auth, json={
        "ids": [code], "start": "2025-01-01", "end": "2026-12-06",
    })
    assert full.status_code == 200
    alerts = full.json()["coverageAlerts"]["missingWindInterbank"]
    assert alerts == [{"bondCode": code, "missingDays": 27, "firstDate": "2026-10-21", "lastDate": "2026-11-26"}]
    listed = client.post("/api/observatory/basket/query", headers=auth, json={
        "search": code, "sort_start": "2025-01-01", "sort_end": "2026-12-06",
    }).json()["items"][0]
    assert listed["coverage"]["missingWindInterbankDays"] == 27
    assert listed["coverage"]["noTradeDays"] == 3

    no_trade_only = client.post("/api/observatory/selection", headers=auth, json={
        "ids": [code], "start": "2026-01-04", "end": "2026-01-06",
    }).json()
    assert no_trade_only["coverageAlerts"]["missingWindInterbank"] == []
    listed = client.post("/api/observatory/basket/query", headers=auth, json={
        "search": code, "sort_start": "2026-01-04", "sort_end": "2026-01-06",
    }).json()["items"][0]
    assert listed["coverage"]["missingWindInterbankDays"] == 0
    assert listed["coverage"]["noTradeDays"] == 3


def test_full_snapshot_metadata_cannot_exempt_missing_dm(tmp_path):
    package = tmp_path / "full.sqlite"
    export_package(GOLDEN, "sqlite", None, True, package)
    target = tmp_path / "empty.sqlite"
    init_database(target)
    preview = preview_package(target, package, "sqlite")
    blocked = {item["bondCode"] for item in preview["blocked_new_bonds"]}
    assert {"149975.SZ", "1428023.IB", "1928001.IB"} == blocked
    assert preview["package_mode"] == "full_snapshot"


def test_missing_optional_sqlite_tables_return_preview_not_500(tmp_path):
    package = tmp_path / "missing-tables.sqlite"
    export_package(GOLDEN, "sqlite", ["102682614.IB"], False, package)
    with sqlite3.connect(package) as connection:
        connection.execute("DROP TABLE dm_valuations")
        connection.execute("DROP TABLE wind_interbank_daily")
        connection.execute("DROP TABLE historical_outstanding")
    target = tmp_path / "target.sqlite"
    init_database(target)
    app = create_app(db_path=target, local_token=TOKEN)
    with TestClient(app, raise_server_exceptions=False) as client:
        with package.open("rb") as stream:
            response = client.post(
                "/api/packages/preview",
                headers={"X-Local-Token": TOKEN, "Origin": "tauri://localhost"},
                files={"file": ("missing-tables.sqlite", stream, "application/vnd.sqlite3")},
            )
    assert response.status_code == 200, response.text
    assert response.json()["new_bonds"] == ["102682614.IB"]
    assert response.json()["blocked_new_bonds"] == []


def test_single_bond_csv_is_not_limited_by_table_page_size(client, auth):
    code = "232680045.IB"
    response = client.get(f"/api/dataset/bonds/{code}/export.csv?table=dm_trades", headers=auth)
    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    with sqlite3.connect(GOLDEN) as connection:
        expected = connection.execute("SELECT count(*) FROM dm_trades WHERE bond_code=?", (code,)).fetchone()[0]
    assert expected > 500
    assert len(rows) == expected
    assert len({row["dedup_hash"] for row in rows}) == expected
