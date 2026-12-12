from __future__ import annotations

import sqlite3

from backend.app.main import create_app
from fastapi.testclient import TestClient
from tests.backend.conftest import TOKEN


def test_dataset_9_tables_and_whitelist(client, auth):
    for table in ("bonds", "dm_valuations", "dm_trades", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding"):
        response = client.get(f"/api/dataset/bonds/149975.SZ/{table}?page=1&page_size=100", headers=auth)
        assert response.status_code == 200, (table, response.text)
        assert {"items", "total", "page", "page_size"} <= response.json().keys()
    for table in ("market_calendar", "curve_registry", "benchmark_curves"):
        assert client.get(f"/api/dataset/public/{table}?page=1&page_size=10", headers=auth).status_code == 200
    for table in ("import_plans", "sqlite_master"):
        assert client.get(f"/api/dataset/bonds/149975.SZ/{table}", headers=auth).status_code == 400


def test_dataset_delete_bond_and_date_range(client, auth, golden_db):
    code = "102682614.IB"
    with sqlite3.connect(golden_db) as connection:
        before_bonds = connection.execute("SELECT count(*) FROM bonds").fetchone()[0]
        first, second = connection.execute(
            "SELECT min(trade_date),max(trade_date) FROM dm_valuations WHERE bond_code=?", (code,)
        ).fetchone()
        total_before = connection.execute("SELECT count(*) FROM dm_valuations WHERE bond_code=?", (code,)).fetchone()[0]
    response = client.post(
        "/api/dataset/delete", headers=auth,
        json={"bond_codes": [code], "mode": "date_range", "start": first, "end": first},
    )
    assert response.status_code == 200, response.text
    with sqlite3.connect(golden_db) as connection:
        assert connection.execute("SELECT count(*) FROM bonds").fetchone()[0] == before_bonds
        remaining = connection.execute("SELECT count(*) FROM dm_valuations WHERE bond_code=?", (code,)).fetchone()[0]
        assert remaining == total_before - response.json()["deleted_rows"]["dm_valuations"]
        assert connection.execute("SELECT count(*) FROM dm_valuations WHERE bond_code=? AND trade_date<?", (code, first)).fetchone()[0] == 0
    response = client.post("/api/dataset/delete", headers=auth, json={"bond_codes": [code], "mode": "bond"})
    assert response.status_code == 200
    with sqlite3.connect(golden_db) as connection:
        assert connection.execute("SELECT count(*) FROM bonds WHERE bond_code=?", (code,)).fetchone()[0] == 0
        for table in ("dm_trades", "dm_valuations", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding"):
            assert connection.execute(f"SELECT count(*) FROM {table} WHERE bond_code=?", (code,)).fetchone()[0] == 0


def test_shutdown_checkpoints_wal_and_invokes_injected_callback(golden_db):
    calls = []
    app = create_app(db_path=golden_db, local_token=TOKEN, on_shutdown=lambda: calls.append("closed"))
    with TestClient(app) as client:
        response = client.post("/api/shutdown", headers={"X-Local-Token": TOKEN})
    assert response.status_code == 200
    assert response.json() == {"status": "shutting_down"}
    assert calls == ["closed"]
    wal = golden_db.with_name(golden_db.name + "-wal")
    assert not wal.exists() or wal.stat().st_size == 0
