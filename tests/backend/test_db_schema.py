from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

from backend.app.db.connection import init_database, open_connection, DatabaseCorruptError
from backend.app.db.dedup import assign_dedup_hashes
from backend.app.paths import get_data_dir, resolve_resource_path


ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "backend" / "resources" / "golden_observatory.sqlite"


def test_resolve_data_dir_priority(monkeypatch, tmp_path):
    override = tmp_path / "isolated"
    monkeypatch.setenv("BOND_OBS_DATA_DIR", str(override))
    assert get_data_dir() == override
    assert override.is_dir()

    monkeypatch.delenv("BOND_OBS_DATA_DIR")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    assert get_data_dir() == tmp_path / "AppData" / "BondObservatory"

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert get_data_dir() == tmp_path / "Library" / "Application Support" / "BondObservatory"

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert get_data_dir() == tmp_path / "xdg" / "BondObservatory"

    source_resource = resolve_resource_path("schema.sql")
    assert source_resource == ROOT / "backend" / "resources" / "schema.sql"
    meipass = tmp_path / "frozen"
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    assert resolve_resource_path("schema.sql") == meipass / "resources" / "schema.sql"


def test_init_db_creates_9_plus_3_tables(tmp_path):
    path = tmp_path / "new.sqlite"
    init_database(path)
    with open_connection(path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert tables == {
            "bonds", "dm_trades", "dm_valuations", "wind_interbank_daily",
            "dm_exchange_daily", "historical_outstanding", "market_calendar",
            "curve_registry", "benchmark_curves", "schema_meta", "import_plans",
            "import_plan_items",
        }
        indexes = connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_autoindex%'"
        ).fetchone()[0]
        assert indexes == 11
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == "2"


def _open_empty(tmp_path):
    path = tmp_path / "constraints.sqlite"
    init_database(path)
    return open_connection(path)


def test_wind_no_trade_check_constraint(tmp_path):
    with _open_empty(tmp_path) as connection:
        connection.execute(
            "INSERT INTO bonds(bond_code,short_name,issuer,market,updated_at) VALUES(?,?,?,?,?)",
            ("232680045.IB", "样例", "样例发行人", "IB", "2026-12-06T00:00:00Z"),
        )
        values = ("232680045.IB", "2026-03-02", "NO_TRADE", 100.5, None, None, "Wind Excel", None, "2026-12-06T00:00:00Z")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO wind_interbank_daily VALUES(?,?,?,?,?,?,?,?,?)", values
            )
        connection.execute(
            "INSERT INTO wind_interbank_daily VALUES(?,?,?,?,?,?,?,?,?)",
            ("232680045.IB", "2026-03-02", "NO_TRADE", None, None, None, "Wind Excel", None, "2026-12-06T00:00:00Z"),
        )


def test_dm_trades_dedup_hash_same_second_idempotent():
    row = {
        "bond_code": "149975.SZ", "trade_date": "2026-03-02", "trade_time": "10:15:30",
        "channel": "DM", "clean_price": 99.1, "ytm_pct": 2.3, "yte_pct": None,
        "volume_wan": 1000,
    }
    first = assign_dedup_hashes([dict(row) for _ in range(3)])
    second = assign_dedup_hashes([dict(row) for _ in range(3)])
    assert [item["seq_in_bucket"] for item in first] == [1, 2, 3]
    assert len({item["dedup_hash"] for item in first}) == 3
    assert all(len(item["dedup_hash"]) == 64 for item in first)
    assert [item["dedup_hash"] for item in first] == [item["dedup_hash"] for item in second]


def test_cascade_delete_bond_clears_children(tmp_path):
    import shutil

    path = tmp_path / "golden.sqlite"
    shutil.copy2(GOLDEN, path)
    with open_connection(path) as connection:
        connection.execute("DELETE FROM bonds WHERE bond_code='149975.SZ'")
        for table in ("dm_trades", "dm_valuations", "dm_exchange_daily", "historical_outstanding"):
            assert connection.execute(
                f"SELECT count(*) FROM {table} WHERE bond_code='149975.SZ'"
            ).fetchone()[0] == 0


def test_single_active_import_plan_partial_unique_index(tmp_path):
    with _open_empty(tmp_path) as connection:
        template = "INSERT INTO import_plans(plan_id,status,channel_mode,date_start,date_end,created_at,updated_at) VALUES(?,?,?,?,?,?,?)"
        connection.execute(template, ("one", "RUNNING", "DM_ONLY", "2026-01-01", "2026-02-01", "now", "now"))
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(template, ("two", "PAUSED_CAPTCHA", "DM_ONLY", "2026-01-01", "2026-02-01", "now", "now"))
        connection.execute(template, ("three", "COMPLETED", "DM_ONLY", "2026-01-01", "2026-02-01", "now", "now"))
        connection.execute(template, ("four", "ABANDONED", "DM_ONLY", "2026-01-01", "2026-02-01", "now", "now"))


def test_open_corrupt_db_raises_error(tmp_path):
    path = tmp_path / "corrupt.sqlite"
    path.write_bytes(b"not a sqlite database" + bytes(range(64)))
    with pytest.raises(DatabaseCorruptError):
        open_connection(path)
