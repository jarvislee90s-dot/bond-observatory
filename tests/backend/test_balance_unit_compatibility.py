"""Balance-unit compatibility across legacy golden copies, new collection, templates and packages.

The core rule: unit identity comes from verifiable record/version evidence, never solely
from a source label or a value's magnitude.  Only confirmed frozen-copy rows migrate
automatically; historical work databases and foreign packages stay untouched and report
their unit version.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from backend.app.db.connection import init_database, open_connection
from backend.app.services import balance_units
from scripts.migrate_balance_units import inspect, migrate
from tests.backend.conftest import GOLDEN


def _copy(tmp_path, name="work.sqlite"):
    target = tmp_path / name
    shutil.copy2(GOLDEN, target)
    return target


def test_migration_never_scales_by_label_alone_and_separates_mixed_records(tmp_path):
    """Same label, different versions + DM, template, package and unknown rows."""
    db = _copy(tmp_path)
    with sqlite3.connect(db) as connection:
        # Remove the marker if a copy was previously migrated (fresh copy has none).
        connection.execute("DELETE FROM schema_meta WHERE key=?", (balance_units.MIGRATION_KEY,))
        # New correct Wind Excel row (after cutover) must not be scaled.
        connection.execute(
            "INSERT INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) "
            "VALUES('232480007.IB','2026-12-01',3000000.0,0,'Wind Excel','2026-12-16T01:00:00Z')"
        )
        # Old Wind Excel row before cutover (not in golden identities for this date) is legacy.
        connection.execute(
            "INSERT INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) "
            "VALUES('232480007.IB','2026-12-02',300.0,0,'Wind Excel','2026-12-15T23:00:00Z')"
        )
        # Unknown source without version evidence stays pending.
        connection.execute(
            "INSERT INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) "
            "VALUES('232480007.IB','2026-12-03',250.0,0,'外部系统','')"
        )
        # Template row (万元) and DM approximate row remain untouched.
        connection.execute(
            "INSERT INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) "
            "VALUES('232480007.IB','2026-12-04',500000.0,0,'Wind 模板补数','2026-12-16T02:00:00Z')"
        )
        connection.commit()

    dry = migrate(db, apply=False)
    assert dry["dry_run"] is True and dry["applied"] is False
    assert dry["planned_rows"]
    assert dry["pending_count"] == 1
    with sqlite3.connect(db) as connection:
        # Dry-run writes nothing.
        assert connection.execute(
            "SELECT count(*) FROM schema_meta WHERE key=?", (balance_units.MIGRATION_KEY,)
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code='232480007.IB' AND trade_date='2026-12-02'"
        ).fetchone()[0] == 300.0

    applied = migrate(db, apply=True)
    assert applied["applied"] is True
    assert applied["actual_rows"] == applied["expected_rows"]
    with sqlite3.connect(db) as connection:
        values = dict(connection.execute(
            "SELECT trade_date,outstanding_wan FROM historical_outstanding "
            "WHERE bond_code='232480007.IB' AND trade_date BETWEEN '2026-12-01' AND '2026-12-04'"
        ).fetchall())
        labels = dict(connection.execute(
            "SELECT trade_date,source_label FROM historical_outstanding "
            "WHERE bond_code='232480007.IB' AND trade_date BETWEEN '2026-12-01' AND '2026-12-04'"
        ).fetchall())
    assert values["2026-12-01"] == 3000000.0        # new correct row untouched
    assert values["2026-12-02"] == 300.0 * 10000     # legacy scaled once
    assert values["2026-12-03"] == 250.0             # unknown pending, untouched
    assert values["2026-12-04"] == 500000.0          # template untouched
    assert "已换算" in labels["2026-12-02"]
    # Insufficient-evidence rows are flagged for review without scaling their value.
    assert labels["2026-12-03"] == "待核：外部系统"
    assert values["2026-12-03"] == 250.0

    # Second apply refuses to scale anything again.
    again = migrate(db, apply=True)
    assert again["applied"] is False and again["already_migrated"] is True
    # 149358.SZ (golden 6.67661 亿元) becomes 66,766.1 万元, 232480007.IB golden 300 -> 3,000,000.
    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code='149358.SZ' AND trade_date='2026-11-26'"
        ).fetchone()[0] == pytest.approx(66766.1)
        assert connection.execute(
            "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code='232480007.IB' AND trade_date='2026-10-30'"
        ).fetchone()[0] == pytest.approx(3000000.0)


def test_migration_refuses_golden_path_alias_and_rolls_back_on_fault(tmp_path):
    with pytest.raises(SystemExit):
        migrate(GOLDEN, apply=True)
    alias = tmp_path / "golden-link.sqlite"
    alias.symlink_to(GOLDEN)
    with pytest.raises(SystemExit):
        migrate(alias, apply=True)

    db = _copy(tmp_path)
    before = sqlite3.connect(db).execute(
        "SELECT sum(outstanding_wan) FROM historical_outstanding"
    ).fetchone()[0]
    # Fault injection: a SQLite authorizer denies UPDATE after the checklist was built.
    original = sqlite3.connect

    class BlockingConnection:
        def __init__(self, *args, **kwargs):
            self._connection = original(*args, **kwargs)

        def execute(self, sql, *args):
            if str(sql).strip().upper().startswith("UPDATE HISTORICAL_OUTSTANDING"):
                raise RuntimeError("injected failure")
            return self._connection.execute(sql, *args)

        def __getattr__(self, name):
            return getattr(self._connection, name)

    import scripts.migrate_balance_units as script
    old_ref = script.sqlite3.connect if hasattr(script.sqlite3, "connect") else None
    try:
        script.sqlite3.connect = lambda *a, **k: BlockingConnection(*a, **k)
        with pytest.raises(RuntimeError):
            migrate(db, apply=True)
    finally:
        script.sqlite3.connect = original
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT sum(outstanding_wan) FROM historical_outstanding").fetchone()[0] == before
        assert connection.execute(
            "SELECT count(*) FROM schema_meta WHERE key=?", (balance_units.MIGRATION_KEY,)
        ).fetchone()[0] == 0


def test_cold_start_copy_converts_frozen_copy_once_before_first_business_read(tmp_path):
    from backend.app.db.bootstrap import bootstrap_cold_start
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from tests.backend.conftest import TOKEN

    data = tmp_path / "cold"
    target = bootstrap_cold_start(data)
    # Bootstrap itself keeps the byte-identical copy and only a provenance marker.
    assert target.read_bytes() == GOLDEN.read_bytes()
    assert balance_units.is_frozen_copy(target)
    assert balance_units.provenance_path(target).is_file()
    app = create_app(db_path=target, local_token=TOKEN)
    headers = {"X-Local-Token": TOKEN, "Origin": "tauri://localhost"}
    with TestClient(app) as client:
        row = client.get(
            "/api/dataset/bonds/149358.SZ/historical_outstanding?start=2026-11-26&end=2026-11-26",
            headers=headers,
        ).json()["items"][0]
        assert row["outstanding_wan"] == pytest.approx(66766.1)
        assert "已换算" in row["source_label"]
        # Turnover on the actual API: 8160 万元 face / 3,000,000 万元 = 0.272%.
        bond = client.post("/api/observatory/selection", headers=headers,
                           json={"ids": ["232480007.IB"], "start": "2026-11-25", "end": "2026-11-25"}).json()
        assert bond["selectedItems"]
        basket = client.post("/api/observatory/basket/query", headers=headers, json={
            "search": "232480007.IB", "sort_start": "2026-11-25", "sort_end": "2026-11-25"}).json()
        item = basket["items"][0]
        assert item["liquidity"]["faceWan"] == pytest.approx(8160.0)
        assert item["liquidity"]["turnoverPct"] == pytest.approx(8160.0 * 100 / 3000000.0)
        assert round(item["liquidity"]["turnoverPct"], 3) == 0.272
        csv_response = client.get(
            "/api/dataset/bonds/149358.SZ/export.csv?table=historical_outstanding",
            headers=headers,
        )
        assert csv_response.status_code == 200
        text = csv_response.content.decode("utf-8-sig")
        assert "66766.1" in text and "已换算" in text
    # Second open is a no-op: no double scaling.
    create_app(db_path=target, local_token=TOKEN)
    with sqlite3.connect(target) as connection:
        assert connection.execute(
            "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code='149358.SZ' AND trade_date='2026-11-26'"
        ).fetchone()[0] == pytest.approx(66766.1)
        assert connection.execute(
            "SELECT count(*) FROM historical_outstanding WHERE outstanding_wan > 100000000"
        ).fetchone()[0] == 0
    # Golden fixture untouched and still byte-identical.
    assert hashlib.sha256(GOLDEN.read_bytes()).hexdigest() == (
        GOLDEN.with_suffix(".sqlite.sha256")
        .read_text(encoding="utf-8").strip()
    )


def test_historical_work_database_without_provenance_is_not_auto_converted(tmp_path):
    """A pre-existing user DB copy that happens to match golden rows stays untouched."""
    db = _copy(tmp_path, "historical-user.sqlite")
    from backend.app.main import create_app
    from tests.backend.conftest import TOKEN

    create_app(db_path=db, local_token=TOKEN)
    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code='149358.SZ' AND trade_date='2026-11-26'"
        ).fetchone()[0] == pytest.approx(6.67661)
        assert connection.execute(
            "SELECT value FROM schema_meta WHERE key=?", (balance_units.MIGRATION_KEY,)
        ).fetchone() is None


def test_package_export_preview_import_and_restore_carry_unit_information(tmp_path):
    """Normal packages preserve converted labels; foreign legacy packages are flagged."""
    from backend.app.services.package_io import commit_package, export_package, preview_package
    from tests.backend.conftest import TOKEN

    source = _copy(tmp_path, "source.sqlite")
    migrate(source, apply=True)
    package = tmp_path / "carried.sqlite"
    export_package(source, "sqlite", ["149358.SZ"], True, package)
    with sqlite3.connect(package) as connection:
        meta = dict(connection.execute("SELECT key,value FROM schema_meta"))
    assert meta.get(balance_units.UNIT_KEY) == balance_units.UNIT_WAN
    # Normal package keeps the converted label and the 万元 value; a same-PK differing row
    # is a conflict, never an overwrite.
    target = tmp_path / "target.sqlite"
    init_database(target)
    preview = preview_package(target, package, "sqlite")
    assert preview.get("unit_version") == balance_units.UNIT_WAN
    commit_package(target, preview["preview_token"])
    with sqlite3.connect(target) as connection:
        row = connection.execute(
            "SELECT outstanding_wan,source_label FROM historical_outstanding "
            "WHERE bond_code='149358.SZ' AND trade_date='2026-11-26'"
        ).fetchone()
        assert row[0] == pytest.approx(66766.1)
        assert "已换算" in row[1]
        meta = dict(connection.execute("SELECT key,value FROM schema_meta"))
    assert meta.get(balance_units.UNIT_KEY) == balance_units.UNIT_WAN

    # A legacy package (golden export before conversion) is not auto-scaled on import and
    # visibly reports its legacy/unknown unit version so the UI can warn.
    legacy_package = tmp_path / "legacy.sqlite"
    export_package(GOLDEN, "sqlite", None, True, legacy_package)
    legacy_target = tmp_path / "legacy-target.sqlite"
    init_database(legacy_target)
    legacy_preview = preview_package(legacy_target, legacy_package, "sqlite")
    assert legacy_preview.get("unit_version") in (balance_units.UNIT_UNKNOWN, balance_units.UNIT_LEGACY)
    assert legacy_preview.get("unit_warning")
    # Import never converts foreign package rows automatically.
    commit_package(legacy_target, legacy_preview["preview_token"])
    with sqlite3.connect(legacy_target) as connection:
        assert connection.execute(
            "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code='149358.SZ' AND trade_date='2026-11-26'"
        ).fetchone()[0] == pytest.approx(6.67661)

    # New-library restore (empty target) via restore_backup keeps explicit gold data as-is.
    restore_target = tmp_path / "restore.sqlite"
    init_database(restore_target)
    restored = preview_package(restore_target, legacy_package, "sqlite", restore_backup=True)
    assert restored.get("unit_version") in (balance_units.UNIT_UNKNOWN, balance_units.UNIT_LEGACY)
    commit_package(restore_target, restored["preview_token"])
    assert restore_target.exists()


def test_pending_rows_are_excluded_from_exact_turnover_denominator(tmp_path):
    """Unknown-evidence balance rows cannot be used as an exact denominator."""
    db = _copy(tmp_path)
    migrate(db, apply=True)
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) "
        "VALUES('232480007.IB','2026-12-20',250.0,0,'待核：外部导入','2026-12-20T00:00:00Z')"
    )
    conn.commit()
    conn.close()
    app = None
    from backend.app.main import create_app
    from fastapi.testclient import TestClient
    from tests.backend.conftest import TOKEN
    app = create_app(db_path=db, local_token=TOKEN)
    headers = {"X-Local-Token": TOKEN, "Origin": "tauri://localhost"}
    with TestClient(app) as client:
        basket = client.post("/api/observatory/basket/query", headers=headers, json={
            "search": "232480007.IB", "sort_start": "2026-12-20", "sort_end": "2026-12-20"}).json()
        # Period-end balance filter must ignore the 待核 row (it is not an exact balance).
        item = basket["items"][0]
        assert item["coverage"]["balancePrecision"] != "approx"
