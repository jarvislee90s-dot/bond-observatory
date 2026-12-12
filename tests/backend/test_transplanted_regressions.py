"""Transplanted counterexamples (schist/borax/dedup probe) on talus shapes.

Isolation: every DB/package lives under tmp_path; the bundled golden fixture
is only ever read or copied, never written. Expected talus shape:
preview_package(db, upload, fmt) -> blocked_new_bonds[].reason (singular),
conflicts_preview[].key/field/localValue/incomingValue, commit ->
inserted_by_table. Tests expecting not-yet-implemented behaviour are kept
red on purpose (see _has_restore param / partial / global dedup handling).
"""
from __future__ import annotations

import csv
import hashlib
import io
import shutil
import sqlite3
from pathlib import Path

import pytest
from openpyxl import Workbook

from backend.app.db.bootstrap import bootstrap_cold_start
from backend.app.db.connection import init_database, open_connection
from backend.app.services import package_io
from backend.app.services.package_io import PackageError, commit_package, export_package, preview_package
from tests.backend.conftest import GOLDEN, TOKEN

NEW_CTRL, NEW_CONF = "999991.IB", "999992.IB"
NO_DM_GOLDEN = {"149975.SZ", "1428023.IB", "1928001.IB"}


def _ro(path):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _cols(conn, table):
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def _preview(db, pkg, fmt, restore_backup=False):
    """Agreed interface: preview_package(..., restore_backup=True)."""
    return preview_package(db, pkg, fmt, restore_backup=restore_backup)


def _blocked_codes(preview):
    return {b.get("bondCode") or b.get("bond_code") for b in preview.get("blocked_new_bonds") or []}


def _blocked_reason(preview, code):
    for b in preview.get("blocked_new_bonds") or []:
        if (b.get("bondCode") or b.get("bond_code")) == code:
            v = b.get("reason") or b.get("reasons") or ""
            return " ".join(v) if isinstance(v, list) else str(v)
    return ""


# ---------------------------------------------------------------- dedup cross-bond

def _dedup_case(tmp_path, name, new_code, trade_hash):
    case = tmp_path / name.lower()
    case.mkdir(parents=True)
    golden = _ro(GOLDEN)
    victim = dict(golden.execute(
        "SELECT * FROM dm_trades ORDER BY bond_code, trade_date, trade_time, dedup_hash LIMIT 1"
    ).fetchone())
    victim_bond = dict(golden.execute(
        "SELECT * FROM bonds WHERE bond_code=?", (victim["bond_code"],)).fetchone())
    assert golden.execute("SELECT count(*) FROM bonds WHERE bond_code IN (?,?)",
                          (NEW_CTRL, NEW_CONF)).fetchone()[0] == 0
    golden.close()
    victim_hash = victim["dedup_hash"]
    source = case / "source.sqlite"
    shutil.copy2(GOLDEN, source)
    conn = sqlite3.connect(source)
    try:
        names = _cols(conn, "bonds")
        bond = dict(victim_bond)
        bond.update(bond_code=new_code, short_name=f"隔离测试券{new_code}",
                    issuer="隔离测试发行人", updated_at="2026-12-06T00:00:00Z")
        conn.execute(f"INSERT INTO bonds ({','.join(names)}) VALUES ({','.join('?' for _ in names)})",
                     [bond.get(n) for n in names])
        trade_names = _cols(conn, "dm_trades")
        trade = dict(victim)
        trade.update(bond_code=new_code, dedup_hash=trade_hash)
        conn.execute("DELETE FROM dm_trades WHERE dedup_hash=?", (victim_hash,))
        conn.execute(f"INSERT INTO dm_trades ({','.join(trade_names)}) VALUES ({','.join('?' for _ in trade_names)})",
                     [trade.get(n) for n in trade_names])
        conn.commit()
    finally:
        conn.close()
    pkg = case / "pkg.sqlite"
    export_package(source, "sqlite", [new_code], False, pkg)
    target = case / "target.sqlite"
    shutil.copy2(GOLDEN, target)
    preview = preview_package(target, pkg, "sqlite")
    commit = commit_package(target, preview["preview_token"])
    with _ro(target) as t:
        post = {
            "bond_present": t.execute("SELECT count(*) FROM bonds WHERE bond_code=?", (new_code,)).fetchone()[0],
            "new_trades": t.execute("SELECT count(*) FROM dm_trades WHERE bond_code=?", (new_code,)).fetchone()[0],
            "new_vals": t.execute("SELECT count(*) FROM dm_valuations WHERE bond_code=?", (new_code,)).fetchone()[0],
            "hash_owner": (t.execute("SELECT bond_code FROM dm_trades WHERE dedup_hash=?",
                                     (victim_hash,)).fetchone() or [None])[0],
        }
    return victim, preview, commit, post


def test_dedup_hash_control_fresh_hash_inserts_bond_and_trade(tmp_path):
    fresh = hashlib.sha256(b"dedup-control-only-999991").hexdigest()
    _, preview, commit, post = _dedup_case(tmp_path, "CONTROL", NEW_CTRL, fresh)
    assert _blocked_codes(preview) == set()
    assert commit["inserted_by_table"]["bonds"] == 1
    assert commit["inserted_by_table"]["dm_trades"] == 1
    assert post["bond_present"] == 1 and post["new_trades"] == 1 and post["new_vals"] == 0


def test_dedup_hash_cross_bond_conflict_must_not_leave_orphan_shell(tmp_path):
    golden = _ro(GOLDEN)
    victim_hash = golden.execute(
        "SELECT dedup_hash FROM dm_trades ORDER BY bond_code, trade_date, trade_time, dedup_hash LIMIT 1"
    ).fetchone()[0]
    golden.close()
    _, preview, commit, post = _dedup_case(tmp_path, "CONFLICT", NEW_CONF, victim_hash)
    # Cross-bond dedup_hash reuse must surface as a conflict and/or block the
    # new bond; above all it must not leave a bond with zero DM rows.
    orphan = post["bond_present"] == 1 and post["new_trades"] == 0 and post["new_vals"] == 0
    assert not orphan, f"orphan shell bond left: preview={preview} commit={commit} post={post}"
    assert NEW_CONF in _blocked_codes(preview) or preview["total_conflicts"] >= 1, preview
    assert post["hash_owner"] != NEW_CONF or post["new_trades"] == 1


def test_global_dedup_hash_conflict_reported_with_full_pk(tmp_path):
    # borax regression adapted to talus shape: same hash, different bond/price.
    case = tmp_path / "ghc"; case.mkdir(parents=True, exist_ok=True)
    db_path = case / "target.sqlite"
    shutil.copy2(GOLDEN, db_path)
    # Build via export so package tables/meta are valid (raw golden copy is
    # rejected for carrying runtime tables), then mutate one trade row.
    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT dedup_hash,bond_code,clean_price FROM dm_trades WHERE clean_price IS NOT NULL LIMIT 1"
    ).fetchone()
    digest, original_code, price = row
    conn.close()
    other = "148775.SZ" if original_code != "148775.SZ" else "148438.SZ"
    package = case / "global-hash.sqlite"
    export_package(db_path, "sqlite", [original_code, other], True, package)
    conn = sqlite3.connect(package)
    conn.execute("UPDATE dm_trades SET bond_code=?,clean_price=? WHERE dedup_hash=?",
                 (other, price + 1, digest))
    conn.commit(); conn.close()
    preview = preview_package(db_path, package, "sqlite")
    hits = [c for c in preview["conflicts_preview"]
            if c.get("table") == "dm_trades" and (
                (isinstance(c.get("key"), dict) and c["key"].get("dedup_hash") == digest)
                or (isinstance(c.get("key"), (list, tuple)) and digest in c["key"])
                or c.get("primaryKey") == [digest] or c.get("primary_key") == [digest])]
    assert hits, preview["conflicts_preview"][:3]
    hit = hits[0]
    assert hit.get("field") in {"clean_price", "bond_code"}
    assert (hit.get("bondCode") or hit.get("localBondCode")) in (original_code, other)


# ---------------------------------------------------------------- invalid row / empty / partial

def test_invalid_new_dm_row_rejected_and_no_bond_commits(tmp_path):
    package = tmp_path / "invalid-dm.xlsx"
    wb = Workbook()
    bonds = wb.active; bonds.title = "bonds"
    bonds.append(["bond_code", "short_name", "issuer", "market"])
    bonds.append(["TESTINVALID.SZ", "无效DM", "测试", "SZ"])
    trades = wb.create_sheet("dm_trades")
    trades.append(["dedup_hash", "bond_code", "trade_date", "channel"])
    trades.append(["bad-hash", "TESTINVALID.SZ", "2026-12-06", "DM"])
    wb.save(package); wb.close()
    target = tmp_path / "t.sqlite"; init_database(target)
    with pytest.raises(PackageError):
        preview_package(target, package, "xlsx")
    conn = sqlite3.connect(target)
    assert conn.execute("SELECT count(*) FROM bonds WHERE bond_code='TESTINVALID.SZ'").fetchone()[0] == 0
    conn.close()


@pytest.mark.parametrize("fmt", ["sqlite", "xlsx"])
def test_empty_selection_package_is_importable(tmp_path, fmt):
    source = tmp_path / "src.sqlite"; shutil.copy2(GOLDEN, source)
    package = tmp_path / f"empty.{fmt}"
    export_package(source, fmt, [], False, package)
    empty = tmp_path / f"empty-target-{fmt}.sqlite"; init_database(empty)
    preview = preview_package(empty, package, fmt)
    assert preview["appendable_count"] == 0
    assert preview["blocked_new_bonds"] == []


def test_missing_optional_xlsx_sheets_marked_partial_not_500(tmp_path):
    package = tmp_path / "minimal.xlsx"
    wb = Workbook(); sheet = wb.active; sheet.title = "bonds"
    sheet.append(["bond_code", "short_name", "issuer", "market"])
    wb.save(package); wb.close()
    empty = tmp_path / "min.sqlite"; init_database(empty)
    preview = preview_package(empty, package, "xlsx")
    assert preview.get("partial") is True
    assert "dm_valuations" in (preview.get("missing_tables") or [])
    assert preview["blocked_new_bonds"] == []


def test_missing_optional_sqlite_tables_marked_partial(tmp_path):
    pkg = tmp_path / "partial.sqlite"
    export_package(GOLDEN, "sqlite", ["102682614.IB"], False, pkg)
    drop = sqlite3.connect(pkg)
    drop.execute("DROP TABLE dm_valuations"); drop.execute("DROP TABLE wind_interbank_daily")
    drop.execute("DROP TABLE historical_outstanding"); drop.commit(); drop.close()
    target = tmp_path / "t.sqlite"; init_database(target)
    preview = preview_package(target, pkg, "sqlite")
    assert preview.get("partial") is True
    assert {"dm_valuations", "wind_interbank_daily"} <= set(preview.get("missing_tables") or [])
    assert preview["new_bonds"] == ["102682614.IB"]


def test_csv_export_keeps_all_trade_rows(client, auth):
    code = "232680045.IB"
    total = client.get(f"/api/dataset/bonds/{code}/dm_trades?page=1&page_size=1", headers=auth).json()["total"]
    resp = client.get(f"/api/dataset/bonds/{code}/export.csv?table=dm_trades", headers=auth)
    assert resp.status_code == 200
    rows = list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))
    assert total == 1549
    assert len(rows) - 1 == total


# ---------------------------------------------------------------- golden restore split
# (conflict 2) Ordinary preview still blocks the 3 DM-less golden bonds;
# golden lossless restore goes through the independent restore path only.

def test_golden_full_snapshot_ordinary_preview_blocks_three_dm_less_bonds(tmp_path):
    package = tmp_path / "full.sqlite"
    export_package(GOLDEN, "sqlite", None, True, package)
    target = tmp_path / "empty.sqlite"; init_database(target)
    preview = preview_package(target, package, "sqlite")
    assert _blocked_codes(preview) == NO_DM_GOLDEN
    assert preview.get("package_mode") == "full_snapshot"


def test_golden_full_restore_via_restore_backup_is_lossless(tmp_path):
    package = tmp_path / "full.sqlite"
    export_package(GOLDEN, "sqlite", None, True, package)
    target = tmp_path / "empty.sqlite"; init_database(target)
    preview = _preview(target, package, "sqlite", restore_backup=True)
    assert preview["blocked_new_bonds"] == []
    commit_package(target, preview["preview_token"])
    for table in package_io.BUSINESS_TABLES:
        with _ro(GOLDEN) as g, _ro(target) as t:
            assert g.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == \
                   t.execute(f"SELECT count(*) FROM {table}").fetchone()[0], table


# ---------------------------------------------------------------- NO_TRADE split
# (conflict 1a) NO_TRADE dates 2026-01-04..06 are silent; other dates alert.

def test_no_trade_window_0104_0106_is_silent(client, auth):
    code = "232680045.IB"
    body = client.post("/api/observatory/selection", headers=auth, json={
        "ids": [code], "start": "2026-01-04", "end": "2026-01-06"}).json()
    assert body["coverageAlerts"]["missingWindInterbank"] == []
    item = client.post("/api/observatory/basket/query", headers=auth, json={
        "search": code, "sort_start": "2026-01-04", "sort_end": "2026-01-06"}).json()["items"][0]
    assert item["coverage"]["missingWindInterbankDays"] == 0
    assert item["coverage"]["noTradeDays"] == 3


def test_no_trade_does_not_mask_27_later_gaps(client, auth):
    code = "232680045.IB"
    body = client.post("/api/observatory/selection", headers=auth, json={
        "ids": [code], "start": "2025-01-01", "end": "2026-12-06"}).json()
    assert body["coverageAlerts"]["missingWindInterbank"] == [
        {"bondCode": code, "missingDays": 27, "firstDate": "2026-10-21", "lastDate": "2026-11-26"}]
    item = client.post("/api/observatory/basket/query", headers=auth, json={
        "search": code, "sort_start": "2025-01-01", "sort_end": "2026-12-06"}).json()["items"][0]
    assert item["coverage"]["missingWindInterbankDays"] == 27
    assert item["coverage"]["noTradeDays"] == 3


# ---------------------------------------------------------------- write-after-cache / calendar

def test_write_after_commit_visible_via_http(tmp_path):
    """Normal write path (HTTP preview+commit) must be visible afterwards."""
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    source = tmp_path / "src.sqlite"; shutil.copy2(GOLDEN, source)
    pkg = tmp_path / "one.sqlite"
    export_package(source, "sqlite", ["102682614.IB"], False, pkg)
    target = tmp_path / "t.sqlite"; init_database(target)
    app = create_app(db_path=target, local_token=TOKEN)
    headers = {"X-Local-Token": TOKEN, "Origin": "tauri://localhost"}
    with TestClient(app) as c:
        assert c.post("/api/observatory/basket/query", headers=headers,
                      json={"search": "102682614.IB"}).json()["total"] == 0
        with pkg.open("rb") as fh:
            r = c.post("/api/packages/preview", headers=headers,
                       files={"file": ("one.sqlite", fh, "application/vnd.sqlite3")})
        assert r.status_code == 200, r.text
        token = r.json()["preview_token"]
        commit = c.post("/api/packages/commit", headers=headers, json={"preview_token": token})
        assert commit.status_code == 200, commit.text
        assert commit.json()["inserted_by_table"]["bonds"] == 1
        listed = c.post("/api/observatory/basket/query", headers=headers,
                        json={"search": "102682614.IB"}).json()
        assert listed["total"] == 1
        assert listed["items"][0]["code"] == "102682614.IB"


def test_market_calendar_bounds_and_2027_fallback(tmp_path):
    target = bootstrap_cold_start(tmp_path / "cal")
    conn = open_connection(target, readonly=True)
    try:
        bounds = conn.execute("SELECT min(trade_date),max(trade_date) FROM market_calendar").fetchone()
        assert bounds[0] == "2025-01-01" and bounds[1] == "2027-12-31"
        markets = {r[0] for r in conn.execute("SELECT DISTINCT market FROM market_calendar")}
        assert markets == {"IB", "SH", "SZ", "BJ"}
        for m in markets:
            overlap = conn.execute(
                "SELECT count(*) FROM market_calendar WHERE market=? AND is_open=0 AND trade_date>='2027-01-01'", (m,)).fetchone()[0]
            assert overlap >= 0
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    finally:
        conn.close()
