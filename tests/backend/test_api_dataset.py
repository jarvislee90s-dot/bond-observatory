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


def test_mixed_balance_visible_in_directory(client, auth, golden_db):
    """A bond with both exact and approximate balance rows is `mixed`, not `exact`.

    Regression from the phase-1 handover: the per-bond helper classified mixed correctly
    while the batched page path still returned `exact` (and hasApproxOutstanding=False), so
    the directory and the dashboard overstated precision. Verified through the real HTTP
    endpoints, not only the helper.
    """
    import sqlite3

    code = "232680045.IB"
    with sqlite3.connect(golden_db) as db:
        db.executemany(
            "INSERT INTO historical_outstanding "
            "(bond_code, trade_date, outstanding_wan, is_approx, source_label, imported_at) "
            "VALUES (?, ?, 1000, ?, ?, ?)",
            [
                (code, "2026-01-05", 0, "Wind Excel", "2026-12-14T00:00:00Z"),
                (code, "2026-01-06", 1, "DM发行规模近似", "2026-12-14T00:00:00Z"),
            ],
        )
        db.commit()

    # Directory endpoint (batched page path).
    page = client.get("/api/dataset/bonds", headers=auth, params={"page_size": 50}).json()
    item = next(row for row in page["items"] if row["id"] == code)
    facts = item["coverage"]
    assert (facts["balancePrecision"], facts["balanceExactRows"], facts["balanceApproxRows"]) == ("mixed", 1, 1)
    assert facts["hasApproxOutstanding"] is True
    assert item["hasApproxOutstanding"] is True
    assert "部分精确" in item["coverageLabel"]

    # The approx filter must select the same bond the label warns about.
    approx = client.get("/api/dataset/bonds", headers=auth, params={"coverage": "approx", "page_size": 50}).json()
    assert code in [row["id"] for row in approx["items"]]

    # Dashboard basket endpoint (a different batched path).
    basket = client.post(
        "/api/observatory/basket/query",
        headers=auth,
        json={"search": code, "page": 1, "page_size": 50, "sort_metric": "code", "sort_dir": "asc"},
    ).json()
    basket_item = next(row for row in basket["items"] if row["id"] == code)
    assert basket_item["coverage"]["balancePrecision"] == "mixed"
    assert basket_item["coverage"]["hasApproxOutstanding"] is True
    assert basket_item["hasApproxOutstanding"] is True
