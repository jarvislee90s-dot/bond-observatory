"""Integration regressions: package metadata distrust and exercise evidence
visibility independent of the display window."""
from __future__ import annotations

import json
import shutil
import sqlite3

import pytest

from backend.app.db.connection import init_database, open_connection
from backend.app.main import create_app
from backend.app.services.package_io import commit_package, export_package, preview_package
from backend.app.services import package_io
from tests.backend.conftest import GOLDEN, TOKEN

CODE = "149358.SZ"


def _table_counts(db):
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in package_io.BUSINESS_TABLES}
    finally:
        conn.close()


def test_sqlite_package_missing_tables_metadata_cannot_hide_populated_table(tmp_path):
    """A package whose schema_meta claims ``dm_trades`` is missing while the
    table physically carries appendable rows: preview must report the table
    as present (derived from the live schema, never from metadata), and
    commit must write exactly the tables/rows preview exposed -- no more."""
    pkg = tmp_path / "lying-metadata.sqlite"
    export_package(GOLDEN, "sqlite", ["102682614.IB"], False, pkg)
    conn = sqlite3.connect(pkg)
    conn.execute(
        "INSERT INTO schema_meta(key,value,updated_at) VALUES('missing_tables',?,?)",
        (json.dumps(["dm_trades", "dm_valuations"]), "2026-12-06T00:00:00Z"))
    conn.commit()
    # Sanity: the tables really carry rows the lie claims are absent.
    assert conn.execute("SELECT count(*) FROM dm_trades").fetchone()[0] > 0
    assert conn.execute("SELECT count(*) FROM dm_valuations").fetchone()[0] > 0
    conn.close()

    target = tmp_path / "target.sqlite"
    init_database(target)
    before = _table_counts(target)
    preview = preview_package(target, pkg, "sqlite")
    # Preview derives missing from the live schema: populated != missing,
    # and their appendable rows are visible in the preview breakdown.
    assert "dm_trades" not in preview["missing_tables"]
    assert "dm_valuations" not in preview["missing_tables"]
    assert preview["appendable_by_table"]["dm_trades"] > 0
    assert preview["appendable_by_table"]["dm_valuations"] > 0
    assert preview["new_bonds"] == ["102682614.IB"]

    result = commit_package(target, preview["preview_token"])
    after = _table_counts(target)
    # Commit writes exactly what preview promised, table by table.
    for table in package_io.BUSINESS_TABLES:
        assert result["inserted_by_table"].get(table, 0) == preview["appendable_by_table"].get(table, 0), table
        assert after[table] - before[table] == result["inserted_by_table"].get(table, 0), table
    assert after["dm_trades"] > 0 and after["dm_valuations"] > 0


def test_selection_june_to_november_keeps_exercise_evidence_matching_basket(tmp_path):
    """Viewing 2026-06..11 must still show the five post-exercise sessions
    after 2026-01-22 (evidence is independent of the display window), and
    selection evidence must equal what the basket picker exposes."""
    from fastapi.testclient import TestClient

    target = tmp_path / "db.sqlite"
    shutil.copy2(GOLDEN, target)
    app = create_app(db_path=target, local_token=TOKEN)
    headers = {"X-Local-Token": TOKEN, "Origin": "tauri://localhost"}
    with TestClient(app) as client:
        selection = client.post("/api/observatory/selection", headers=headers, json={
            "ids": [CODE], "start": "2026-06-01", "end": "2026-11-30"}).json()
        assert selection["selectedItems"], selection
        item = next(i for i in selection["selectedItems"] if i["id"] == CODE)
        post = item["postExerciseBalance"]
        assert post["exerciseDate"] == "2026-01-22"
        assert [d for d, _ in post["days"]] == [
            "2026-01-23", "2026-01-26", "2026-01-27", "2026-01-28", "2026-01-29"]
        assert all(status == "positive" for _, status in post["days"])
        assert post["firstPositiveDate"] == "2026-01-23"

        basket = client.post("/api/observatory/basket/query", headers=headers, json={
            "ids": [CODE], "sort_start": "2026-06-01", "sort_end": "2026-11-30"}).json()
        assert basket["total"] == 1
        picked = basket["items"][0]
        assert picked["code"] == CODE
        # Same evidence object through both read paths.
        assert picked["postExerciseBalance"] == post
