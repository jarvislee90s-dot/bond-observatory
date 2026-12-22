from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from backend.app.db.bootstrap import bootstrap_cold_start
from backend.app.main import create_app
from scripts.gen_stress_catalog import generate_stress_db


ROOT = Path(__file__).resolve().parents[2]
RESOURCES = ROOT / "backend" / "resources"
GOLDEN = RESOURCES / "golden_observatory.sqlite"


def _calendar_dates():
    document = json.loads((RESOURCES / "fallback_calendar.json").read_text())
    assert document["version"] == "2027-12-31"
    assert set(document["markets"]) == {"IB", "SH", "SZ", "BJ"}
    result = {}
    for market, values in document["markets"].items():
        assert set(values) == {"open", "closed"}
        assert not set(values["open"]) & set(values["closed"])
        dates = sorted(values["open"] + values["closed"])
        assert values["open"] and values["closed"]
        result[market] = dates
    return result


def test_fallback_calendar_covers_four_markets_through_2027():
    # The checked-in immutable baseline starts on 2025-01-01; do not rewrite it.
    for dates in _calendar_dates().values():
        assert dates[0] == "2025-01-01"
        assert dates[-1] == "2027-12-31"


def test_golden_fixture_20_to_30_bonds_manifest_and_sha256():
    digest = hashlib.sha256(GOLDEN.read_bytes()).hexdigest()
    assert digest == (RESOURCES / "golden_observatory.sqlite.sha256").read_text().strip()
    manifest = json.loads((RESOURCES / "golden_manifest.json").read_text())
    expected = set(manifest["mandatory_bonds"]) | set(manifest["extension_bonds"])
    with sqlite3.connect(f"file:{GOLDEN}?mode=ro", uri=True) as connection:
        codes = {row[0] for row in connection.execute("SELECT bond_code FROM bonds")}
        assert 20 <= len(codes) <= 30
        assert codes == expected
        assert set(manifest["mandatory_bonds"]) <= codes
        for table in ("bonds", "dm_trades", "dm_valuations", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding", "benchmark_curves"):
            real_columns = [row[1] for row in connection.execute(f"PRAGMA table_info({table})") if "REAL" in row[2].upper()]
            if not real_columns:
                continue
            columns = ",".join(real_columns)
            for values in connection.execute(f"SELECT {columns} FROM {table}"):
                assert all(value is None or math.isfinite(value) for value in values)


def test_golden_fixture_special_cases():
    with sqlite3.connect(f"file:{GOLDEN}?mode=ro", uri=True) as connection:
        approx = connection.execute(
            "SELECT is_approx,source_label FROM historical_outstanding WHERE bond_code='240531.SH'"
        ).fetchall()
        assert approx and all(row == (1, "DM发行规模近似") for row in approx)
        no_trade = connection.execute(
            "SELECT avg_clean_price,face_volume_wan,amount_wan FROM wind_interbank_daily WHERE bond_code='232680045.IB' AND fetch_status='NO_TRADE'"
        ).fetchall()
        assert len(no_trade) >= 2 and all(row == (None, None, None) for row in no_trade)
        open_days = [row[0] for row in connection.execute("SELECT trade_date FROM market_calendar WHERE market='IB' AND is_open=1 ORDER BY trade_date")]
        positions = {date: index for index, date in enumerate(open_days)}
        gaps = [row[0] for row in connection.execute(
            "SELECT v.trade_date FROM dm_valuations v LEFT JOIN wind_interbank_daily w ON w.bond_code=v.bond_code AND w.trade_date=v.trade_date WHERE v.bond_code='232480007.IB' AND w.bond_code IS NULL ORDER BY v.trade_date"
        )]
        longest = current = 0
        previous = None
        for date in gaps:
            current = current + 1 if previous is not None and positions[date] == positions[previous] + 1 else 1
            longest = max(longest, current)
            previous = date
        assert longest >= 15
        assert connection.execute("SELECT count(*) FROM curve_registry").fetchone()[0] > 0
        assert connection.execute("SELECT min(trade_date),max(trade_date) FROM benchmark_curves").fetchone() == connection.execute("SELECT min(trade_date),max(trade_date) FROM dm_valuations").fetchone()


def test_verify_only_cli_and_cold_start_bootstrap(tmp_path):
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_golden_fixture.py"), "--verify-only"],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "OK: golden fixture & fallback_calendar verified" in completed.stdout
    source_sha = hashlib.sha256(GOLDEN.read_bytes()).hexdigest()
    target = bootstrap_cold_start(tmp_path)
    assert target == tmp_path / "observatory_v2.sqlite"
    # Phase 1 (cold start): the copy is byte-identical to the source fixture.
    assert hashlib.sha256(target.read_bytes()).hexdigest() == source_sha
    # Source fixture is untouched by cold start.
    assert hashlib.sha256(GOLDEN.read_bytes()).hexdigest() == source_sha
    assert not list(tmp_path.glob("*.tmp"))
    with sqlite3.connect(target) as connection:
        assert connection.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        assert connection.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0] == "2"
    # Phase 2 (app open): WAL is enabled by create_app, never by bootstrap
    # and never by the test itself. Query the actual mode afterwards ---
    # setting it here would only prove the setter works.
    create_app(db_path=target)
    with sqlite3.connect(target) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    # Logical data must still match the source fixture row-for-row on all
    # 9 business tables after WAL enablement.
    golden = sqlite3.connect(f"file:{GOLDEN}?mode=ro", uri=True)
    tables = ("bonds", "dm_trades", "dm_valuations", "wind_interbank_daily",
              "dm_exchange_daily", "historical_outstanding", "market_calendar",
              "curve_registry", "benchmark_curves")
    orders = {
        "bonds": "bond_code", "dm_trades": "dedup_hash",
        "dm_valuations": "bond_code,trade_date", "wind_interbank_daily": "bond_code,trade_date",
        "dm_exchange_daily": "bond_code,trade_date", "historical_outstanding": "bond_code,trade_date",
        "market_calendar": "market,trade_date", "curve_registry": "curve_id",
        "benchmark_curves": "curve_id,trade_date,tenor_years",
    }
    with sqlite3.connect(target) as connection:
        for table in tables:
            expected = golden.execute(f"SELECT * FROM {table} ORDER BY {orders[table]}").fetchall()
            actual = connection.execute(f"SELECT * FROM {table} ORDER BY {orders[table]}").fetchall()
            if table == "historical_outstanding":
                # A confirmed fresh copy of the frozen sample is converted once at first
                # app open (万元); the bundled fixture keeps its protected legacy bytes.
                assert len(actual) == len(expected)
                assert all("已换算" in row[4] or "DM" in row[4] for row in actual)
                assert connection.execute(
                    "SELECT value FROM schema_meta WHERE key='balance_unit_version'"
                ).fetchone()[0] == "wan_v2"
            else:
                assert actual == expected, table
    golden.close()
    # An existing valid user database is never replaced by the fixture.
    with sqlite3.connect(target) as connection:
        connection.execute("INSERT INTO schema_meta VALUES('user_sentinel','keep','now')")
    bootstrap_cold_start(tmp_path)
    with sqlite3.connect(target) as connection:
        assert connection.execute("SELECT value FROM schema_meta WHERE key='user_sentinel'").fetchone()[0] == "keep"
    # Source digest protection holds throughout.
    assert hashlib.sha256(GOLDEN.read_bytes()).hexdigest() == source_sha


def test_create_app_rejects_explicit_bundled_golden_path():
    # Phase 2 guard: the bundled sample is read-only and must never
    # become the work database (WAL/writes would mutate the shipped file).
    with pytest.raises(ValueError, match="bundled"):
        create_app(db_path=GOLDEN)


def test_stress_generator_creates_50k_bonds(tmp_path):
    output = tmp_path / "stress.sqlite"
    summary = generate_stress_db(GOLDEN, output, count=50000, seed=20261206)
    assert summary["bond_count"] == 50000
    with sqlite3.connect(output) as connection:
        assert connection.execute("SELECT count(*) FROM bonds").fetchone()[0] == 50000
        original = {row[0] for row in connection.execute("SELECT bond_code FROM bonds WHERE bond_code NOT LIKE 'SYN-%'")}
        assert len(original) == 24
        daily_rows = connection.execute("SELECT (SELECT count(*) FROM dm_exchange_daily)+(SELECT count(*) FROM wind_interbank_daily)").fetchone()[0]
        assert daily_rows >= 1_000_000


def test_2027_ib_cold_start_uses_joint_notice(tmp_path):
    calendar = json.loads((RESOURCES / "fallback_calendar.json").read_text(encoding="utf-8"))
    opens = {day for day in calendar["markets"]["IB"]["open"] if day.startswith("2027-")}
    closed = {day for day in calendar["markets"]["IB"]["closed"] if day.startswith("2027-")}
    assert (len(opens), len(closed)) == (248, 117)
    assert {
        "2027-01-04", "2027-01-05", "2027-01-06", "2027-01-31", "2027-02-04",
        "2027-02-14", "2027-04-06", "2027-05-08", "2027-06-11", "2027-06-14",
        "2027-09-13", "2027-09-14", "2027-09-26", "2027-10-08", "2027-10-09",
    } <= opens
    assert "2027-06-09" in closed
    target = bootstrap_cold_start(tmp_path)
    with sqlite3.connect(target) as db:
        rows = db.execute(
            "SELECT trade_date,is_open,source FROM market_calendar "
            "WHERE market='IB' AND trade_date BETWEEN '2027-01-01' AND '2027-12-31'"
        ).fetchall()
    assert {day for day, is_open, _ in rows if is_open} == opens
    assert {day for day, is_open, _ in rows if not is_open} == closed
    assert {source for _, _, source in rows} == {"cfets_cdc_shch_2026-12-21"}


def test_2027_ib_warm_start_updates_only_legacy_fallback_and_gap_plan(golden_db, caplog):
    from contextlib import closing

    from backend.app.db.connection import open_connection
    from backend.app.providers.gap_planner import compute_bond_gap

    # Restore legacy statuses on a disposable copy; add a conflicting custom
    # row and a missing date to make sure startup does not overwrite/backfill them.
    with closing(sqlite3.connect(golden_db)) as db, db:
        db.executemany(
            "UPDATE market_calendar SET is_open=?,source=? WHERE market=? AND trade_date=?",
            [
                (0, "fallback", "IB", "2027-01-04"), (0, "fallback", "IB", "2027-01-05"),
                (0, "fallback", "IB", "2027-01-06"), (0, "fallback", "IB", "2027-01-31"),
                (1, "fallback", "IB", "2027-06-09"), (0, "custom", "IB", "2027-10-08"),
                (0, "fallback", "SH", "2027-01-04"), (0, "fallback", "IB", "2026-01-05"),
            ],
        )
        db.execute("DELETE FROM market_calendar WHERE market='IB' AND trade_date='2027-10-09'")
        db.execute("INSERT INTO schema_meta VALUES('user_sentinel','keep','now')")

    with closing(sqlite3.connect(golden_db)) as db:
        before = db.execute("SELECT market,trade_date,is_open,source FROM market_calendar ORDER BY market,trade_date").fetchall()
        bonds = db.execute("SELECT * FROM bonds ORDER BY bond_code").fetchall()

    create_app(db_path=golden_db)
    with closing(open_connection(golden_db)) as db:
        after = [tuple(row) for row in db.execute("SELECT market,trade_date,is_open,source FROM market_calendar ORDER BY market,trade_date")]
        assert [tuple(row) for row in db.execute("SELECT * FROM bonds ORDER BY bond_code")] == bonds
        assert db.execute("SELECT value FROM schema_meta WHERE key='user_sentinel'").fetchone()[0] == "keep"
        bond = {"bond_code": "232480007.IB", "market": "IB"}
        for start, end, expected in (
            ("2027-01-04", "2027-01-06", ["2027-01-04", "2027-01-05", "2027-01-06"]),
            ("2027-01-31", "2027-01-31", ["2027-01-31"]),
            ("2027-06-09", "2027-06-09", []),
        ):
            assert compute_bond_gap(db, bond, start, end, "DM_WIND", True).wind_ib_missing_dates == expected

    expected = {
        ("IB", day, is_open, "cfets_cdc_shch_2026-12-21")
        for day, is_open in (
            ("2027-01-04", 1), ("2027-01-05", 1), ("2027-01-06", 1),
            ("2027-01-31", 1), ("2027-06-09", 0),
        )
    }
    # Before the patch, the old fixture also has legacy rows on other changed
    # dates. After it, all unchanged rows in this synthetic warm copy must stay put.
    assert set(after) - set(before) == expected
    assert "2027-10-08" in caplog.text
    create_app(db_path=golden_db)
    with closing(sqlite3.connect(golden_db)) as db:
        assert db.execute("SELECT market,trade_date,is_open,source FROM market_calendar ORDER BY market,trade_date").fetchall() == after
