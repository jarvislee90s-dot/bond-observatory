"""Real-socket HTTP package lifecycle checks."""
from __future__ import annotations

import socket
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
import uvicorn
from openpyxl import Workbook

from backend.app.db.bootstrap import bootstrap_cold_start
from backend.app.db.connection import init_database
from backend.app.main import create_app
from tests.backend.conftest import GOLDEN, TOKEN

HEADERS = {"X-Local-Token": TOKEN, "Origin": "tauri://localhost"}
ROUNDTRIP = ["232480005.IB", "148438.SZ", "102682614.IB", "240531.SH"]


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def live(db):
    port = _free_port()
    app = create_app(db_path=Path(db), local_token=TOKEN)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=server.run, daemon=True); th.start()
    client = httpx.Client(base_url=f"http://127.0.0.1:{port}", headers=HEADERS, timeout=30.0, trust_env=False)
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                if client.get("/api/health").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                raise AssertionError("live server not ready")
            time.sleep(0.05)
        yield client
    finally:
        client.close(); server.should_exit = True; th.join(timeout=5)


@pytest.fixture()
def golden_db(tmp_path):
    return bootstrap_cold_start(tmp_path / "source")


@pytest.fixture()
def empty_db(tmp_path):
    db = tmp_path / "target.sqlite"; init_database(db); return db


def _download(client, fmt, codes):
    r = client.post("/api/packages/export", json={"format": fmt, "bond_codes": codes, "include_public": True})
    assert r.status_code == 200, r.text
    return r.content


def _upload(client, fmt, payload, name=None):
    return client.post("/api/packages/preview",
                       files={"file": (name or f"package.{fmt}", payload, "application/octet-stream")})


def test_live_roundtrip_sqlite_and_xlsx(golden_db, tmp_path):
    with live(golden_db) as source:
        for fmt in ("sqlite", "xlsx"):
            target_db = tmp_path / f"t-{fmt}.sqlite"; init_database(target_db)
            payload = _download(source, fmt, ROUNDTRIP)
            with live(target_db) as target:
                preview = _upload(target, fmt, payload)
                assert preview.status_code == 200, (fmt, preview.text)
                body = preview.json()
                assert body["new_bonds"] == sorted(ROUNDTRIP), (fmt, body.get("blocked_new_bonds"))
                assert body["blocked_new_bonds"] == []
                commit = target.post("/api/packages/commit", json={"preview_token": body["preview_token"]})
                assert commit.status_code == 200, (fmt, commit.text)
                assert commit.json()["inserted_by_table"]["bonds"] == len(ROUNDTRIP)
            conn = sqlite3.connect(target_db)
            try:
                for table in ("bonds", "dm_valuations", "dm_trades", "wind_interbank_daily",
                              "dm_exchange_daily", "historical_outstanding", "market_calendar",
                              "curve_registry", "benchmark_curves"):
                    assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] > 0, table
            finally:
                conn.close()


def test_live_new_bond_missing_dm_blocked_both_formats(empty_db, tmp_path):
    # Build minimal packages carrying only a DM-less bond.
    for fmt in ("sqlite", "xlsx"):
        if fmt == "sqlite":
            pkg = tmp_path / "new.sqlite"
            from backend.app.services.package_io import export_package
            export_package(GOLDEN, "sqlite", ["149975.SZ"], False, pkg)
            conn = sqlite3.connect(pkg)
            conn.execute("DELETE FROM dm_valuations"); conn.execute("DELETE FROM dm_trades")
            conn.commit(); conn.close()
            payload = pkg.read_bytes()
        else:
            from backend.app.services.package_io import export_package
            p = tmp_path / "new.xlsx"
            # 149975.SZ has zero DM rows in golden, so its xlsx is DM-less.
            export_package(GOLDEN, "xlsx", ["149975.SZ"], False, p)
            payload = p.read_bytes()
        with live(empty_db) as client:
            r = _upload(client, fmt, payload, name=f"new.{fmt}")
            assert r.status_code == 200, (fmt, r.text)
            body = r.json()
            codes = [b["bondCode"] for b in body["blocked_new_bonds"]]
            assert ("149975.SZ" in codes) or ("999999.IB" in codes), body
            reason = body["blocked_new_bonds"][0].get("reason") or body["blocked_new_bonds"][0].get("reasons") or ""
            assert "DM" in str(reason)
            commit = client.post("/api/packages/commit", json={"preview_token": body["preview_token"]})
            assert commit.status_code == 200, (fmt, commit.text)
            assert commit.json()["inserted_by_table"]["bonds"] == 0
    conn = sqlite3.connect(empty_db)
    try:
        assert conn.execute("SELECT count(*) FROM bonds WHERE bond_code IN ('149975.SZ','999999.IB')").fetchone()[0] == 0
    finally:
        conn.close()


def test_live_rejects_wrong_magic_with_400(empty_db):
    with live(empty_db) as client:
        r = _upload(client, "sqlite", b"definitely-not-sqlite" * 10)
        assert r.status_code == 400
        assert "magic" in r.json()["detail"]


def test_live_68_conflicts_truncated_and_local_values_kept(golden_db, tmp_path):
    conn = sqlite3.connect(golden_db)
    cols = [d[1] for d in conn.execute("PRAGMA table_info(dm_valuations)")]
    local = conn.execute("SELECT * FROM dm_valuations WHERE bond_code='232480005.IB' ORDER BY trade_date LIMIT 68").fetchall()
    conn.close()
    assert len(local) == 68
    # First open of a confirmed frozen-sample copy converts its legacy balance rows once
    # (万元). Export after that conversion so the 68 valuation conflicts are the only
    # differences between package and local library.
    from backend.app.services import balance_units
    balance_units.maybe_convert_frozen_copy(golden_db)
    from backend.app.services.package_io import export_package
    pkg = tmp_path / "conf.sqlite"
    export_package(golden_db, "sqlite", ["232480005.IB"], False, pkg)
    conn = sqlite3.connect(pkg)
    for row in local:
        rec = dict(zip(cols, row)); rec["clean_price"] = rec["clean_price"] + 1.0
        sets = ",".join(f"{c}=?" for c in cols)
        conn.execute(f"UPDATE dm_valuations SET {sets} WHERE bond_code=? AND trade_date=?",
                     [*(rec[c] for c in cols), rec["bond_code"], rec["trade_date"]])
    conn.commit(); conn.close()
    with live(golden_db) as client:
        r = _upload(client, "sqlite", pkg.read_bytes(), name="conf.sqlite")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["total_conflicts"] == 68, body["total_conflicts"]
        assert len(body["conflicts_preview"]) == 50
        assert body["truncated"] is True
        commit = client.post("/api/packages/commit", json={"preview_token": body["preview_token"]})
        assert commit.status_code == 200
    conn = sqlite3.connect(golden_db)
    try:
        for row in local:
            rec = dict(zip(cols, row))
            stored = conn.execute("SELECT clean_price FROM dm_valuations WHERE bond_code=? AND trade_date=?",
                                  (rec["bond_code"], rec["trade_date"])).fetchone()[0]
            assert stored == rec["clean_price"]
    finally:
        conn.close()
