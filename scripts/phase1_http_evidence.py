from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx

from backend.app.db.connection import init_database
from backend.app.services.package_io import export_package

PYTHON = ROOT / ".venv" / "bin" / "python"
GOLDEN = ROOT / "backend" / "resources" / "golden_observatory.sqlite"
WORK = ROOT / ".tmp" / "http-evidence"


def emit(label, value):
    print(label + "=" + json.dumps(value, ensure_ascii=False, separators=(",", ":")), flush=True)


def free_port():
    with socket.socket() as stream:
        stream.bind(("127.0.0.1", 0))
        return stream.getsockname()[1]


def prepare(name, source=GOLDEN, empty=False):
    directory = WORK / name
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True)
    target = directory / "observatory_v2.sqlite"
    if empty:
        init_database(target)
    elif source:
        shutil.copy2(source, target)
    return directory, target


@contextmanager
def server(name, source=GOLDEN, empty=False, prepared=None):
    directory, target = prepared or prepare(name, source, empty)
    port = free_port()
    token = secrets.token_hex(32)
    environment = os.environ.copy()
    environment.update({"BOND_OBS_DATA_DIR": str(directory), "BOND_OBS_PORT": str(port), "BOND_OBS_TOKEN": token})
    log_path = WORK / f"{name}-server.log"
    with log_path.open("w") as log:
        process = subprocess.Popen([str(PYTHON), "backend/sidecar_entry.py"], cwd=ROOT, env=environment,
                                   stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        base_url = f"http://127.0.0.1:{port}"
        client = httpx.Client(base_url=base_url, headers={"X-Local-Token": token, "Origin": "tauri://localhost"},
                              timeout=30, trust_env=False)
        started = time.perf_counter()
        try:
            while True:
                if process.poll() is not None:
                    raise RuntimeError(f"Server exited early; see {log_path}")
                try:
                    health = client.get("/api/health")
                    if health.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if time.perf_counter() - started > 10:
                    raise RuntimeError("Server health exceeded 10 seconds")
                time.sleep(0.05)
            emit(f"SERVER_{name}", {"status": health.json()["status"], "bond_count": health.json()["bond_count"],
                                    "dynamic_port": port, "health_ms": round((time.perf_counter() - started) * 1000, 2)})
            yield client, target, port
        finally:
            try:
                response = client.post("/api/shutdown")
                if response.status_code != 200:
                    print("SHUTDOWN_ERROR", response.status_code, response.text, flush=True)
            except httpx.HTTPError as exc:
                print("SHUTDOWN_ERROR", type(exc).__name__, flush=True)
            client.close()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
            emit(f"SERVER_EXIT_{name}", {"returncode": process.returncode})


def stress():
    prepared = prepare("stress", ROOT / ".tmp" / "stress_50k.sqlite")
    database = prepared[1]
    with sqlite3.connect(database) as connection:
        bounds = connection.execute(
            "SELECT min(trade_date),max(trade_date),count(*) FROM wind_interbank_daily WHERE bond_code LIKE 'SYN-%' AND fetch_status='OK'"
        ).fetchone()
        bond_count = connection.execute("SELECT count(*) FROM bonds").fetchone()[0]
    assert bond_count == 50000 and bounds[2] > 900_000
    durations = []
    with server("stress", prepared=prepared) as (client, _, _):
        first_payload = None
        for index in range(20):
            payload = {"search": f"合成发行人{index:04d}", "market": "IB", "sort_metric": "face", "sort_dir": "desc",
                       "sort_start": bounds[0], "sort_end": bounds[1], "page": 1, "page_size": 50}
            started = time.perf_counter()
            response = client.post("/api/observatory/basket/query", json=payload)
            elapsed = (time.perf_counter() - started) * 1000
            durations.append(elapsed)
            assert response.status_code == 200, response.text
            body = response.json()
            assert 0 < body["total"] <= 50 and len(body["items"]) == body["total"]
            assert all(item["id"].startswith("SYN-") and item["liquidity"]["faceWan"] > 0 and item["liquidity"]["tradeDays"] == 60
                       for item in body["items"])
            if first_payload is None:
                first_payload = payload
                emit("STRESS_HTTP_REQUEST", payload)
                emit("STRESS_HTTP_RESPONSE", {"status": response.status_code, "total": body["total"], "page_size": body["page_size"],
                                              "items": [{"id": item["id"], "issuer": item["issuer"], "liquidity": item["liquidity"]}
                                                        for item in body["items"][:3]]})
        with sqlite3.connect(database) as connection:
            evidence = connection.execute(
                "SELECT count(DISTINCT b.bond_code),count(w.trade_date),round(sum(w.face_volume_wan),6) "
                "FROM bonds b JOIN wind_interbank_daily w ON w.bond_code=b.bond_code "
                "WHERE b.issuer='合成发行人0000' AND b.market='IB' AND w.fetch_status='OK' AND w.trade_date BETWEEN ? AND ?",
                (bounds[0], bounds[1]),
            ).fetchone()
            sample = connection.execute(
                "SELECT bond_code,trade_date,face_volume_wan FROM wind_interbank_daily "
                "WHERE bond_code LIKE 'SYN-%' AND trade_date BETWEEN ? AND ? ORDER BY bond_code,trade_date LIMIT 1",
                (bounds[0], bounds[1]),
            ).fetchone()
    ordered = sorted(durations)
    p95 = ordered[19 - 1]
    emit("STRESS_SQL_EVIDENCE", {"bond_count": bond_count, "synthetic_wind_bounds": bounds,
                                 "issuer_0000_matching_bonds": evidence[0], "issuer_0000_matching_rows": evidence[1],
                                 "issuer_0000_face_sum_wan": evidence[2], "sample_row": sample})
    emit("STRESS_HTTP_LATENCY", {"requests": 20, "p50_ms": round(ordered[9], 3), "p95_ms": round(p95, 3),
                                 "max_ms": round(max(durations), 3), "all_hit_nonzero_60day_synthetic_rows": True})
    assert p95 < 100


def wind():
    prepared = prepare("wind")
    database = prepared[1]
    days = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]
    with sqlite3.connect(database) as connection:
        for code, name in (("TESTDMONLY.IB", "纯DM测试"), ("TESTGAPPED.IB", "首尾缺口测试"), ("TESTNOTRADE.IB", "无成交测试")):
            connection.execute("INSERT INTO bonds(bond_code,short_name,issuer,market,updated_at) VALUES(?,?,?,?,?)",
                               (code, name, "HTTP边界发行人", "IB", "2026-12-06T00:00:00Z"))
            connection.executemany(
                "INSERT INTO dm_valuations(bond_code,trade_date,clean_price,ytm_pct,valuation_source,imported_at) VALUES(?,?,?,?,?,?)",
                [(code, day, 99.5, 2.1, "DM中债估值", "2026-12-06T00:00:00Z") for day in days])
        connection.executemany(
            "INSERT INTO wind_interbank_daily(bond_code,trade_date,fetch_status,avg_clean_price,face_volume_wan,amount_wan,imported_at) VALUES(?,?,?,?,?,?,?)",
            [("TESTGAPPED.IB", day, "OK", 99.5, 1000, 995, "2026-12-06T00:00:00Z") for day in days[1:3]])
        connection.executemany(
            "INSERT INTO wind_interbank_daily(bond_code,trade_date,fetch_status,imported_at) VALUES(?,?,?,?)",
            [("TESTNOTRADE.IB", day, "NO_TRADE", "2026-12-06T00:00:00Z") for day in days])
    expected = {"TESTDMONLY.IB": (5, 0, 1), "TESTGAPPED.IB": (3, 0, 1), "TESTNOTRADE.IB": (0, 5, 0),
                "232680045.IB": (0, 3, 0)}
    with server("wind", prepared=prepared) as (client, _, _):
        for code, wanted in expected.items():
            start, end = (days[0], days[-1]) if code.startswith("TEST") else ("2025-01-01", "2026-12-06")
            selection_payload = {"ids": [code], "start": start, "end": end, "details": False}
            selection = client.post("/api/observatory/selection", json=selection_payload)
            basket_payload = {"search": code, "market": "IB", "sort_start": start, "sort_end": end, "page": 1, "page_size": 50}
            basket = client.post("/api/observatory/basket/query", json=basket_payload)
            filtered = client.post("/api/observatory/basket/query", json={**basket_payload, "coverage_filter": "missing_wind"})
            assert selection.status_code == basket.status_code == filtered.status_code == 200
            alerts = selection.json()["coverageAlerts"]["missingWindInterbank"]
            item = basket.json()["items"][0]
            actual = (alerts[0]["missingDays"] if alerts else 0, item["coverage"]["noTradeDays"], filtered.json()["total"])
            assert actual == wanted, (code, actual, wanted)
            assert item["coverage"]["missingWindInterbankDays"] == wanted[0]
            emit("WIND_INPUT", {"code": code, "selection": selection_payload, "basket": basket_payload})
            emit("WIND_OUTPUT", {"code": code, "coverageAlerts": selection.json()["coverageAlerts"],
                                 "listCoverage": item["coverage"], "missingWindFilterTotal": filtered.json()["total"]})
        raw = client.get(f"/api/dataset/bonds/TESTNOTRADE.IB/wind_interbank_daily?start={days[0]}&end={days[-1]}&page_size=10")
        emit("NO_TRADE_RAW_HTTP", {"status": raw.status_code, "rows": raw.json()["items"]})
        assert all(row["fetch_status"] == "NO_TRADE" and row["avg_clean_price"] is None and
                   row["face_volume_wan"] is None and row["amount_wan"] is None for row in raw.json()["items"])


def preview_and_commit(client, path):
    with path.open("rb") as stream:
        response = client.post("/api/packages/preview", files={"file": (path.name, stream, "application/octet-stream")})
    assert response.status_code == 200, response.text
    preview = response.json()
    commit = client.post("/api/packages/commit", json={"preview_token": preview["preview_token"]})
    assert commit.status_code == 200, commit.text
    return preview, commit.json()


def package_summary(preview):
    return {"new_bonds": preview["new_bonds"], "blocked_new_bonds": preview["blocked_new_bonds"],
            "appendable_count": preview["appendable_count"], "total_conflicts": preview["total_conflicts"],
            "conflicts_preview_length": len(preview["conflicts_preview"]), "truncated": preview["truncated"],
            "first_conflict": preview["conflicts_preview"][:1]}


def packages():
    exported = {}
    with server("package-source") as (client, _, _):
        for fmt in ("sqlite", "xlsx"):
            response = client.post("/api/packages/export", json={"format": fmt, "bond_codes": ["148775.SZ"], "include_public": True})
            assert response.status_code == 200, response.text
            path = WORK / f"roundtrip.{fmt}"
            path.write_bytes(response.content)
            exported[fmt] = path
            emit("PACKAGE_HTTP_EXPORT", {"format": fmt, "status": response.status_code, "bytes": len(response.content),
                                         "sha256": hashlib.sha256(response.content).hexdigest()})
    for fmt, path in exported.items():
        prepared = prepare(f"roundtrip-{fmt}", empty=True)
        with server(f"roundtrip-{fmt}", prepared=prepared) as (client, target, _):
            preview, commit = preview_and_commit(client, path)
            emit("PACKAGE_ROUNDTRIP_PREVIEW", {"format": fmt, **package_summary(preview)})
            emit("PACKAGE_ROUNDTRIP_COMMIT", {"format": fmt, "result": commit})
            assert commit["inserted_by_table"]["bonds"] == 1 and commit["inserted_by_table"]["dm_trades"] == 697
            listed = client.get("/api/dataset/bonds?q=148775.SZ").json()
            assert listed["total"] == 1

    blocked_paths = {}
    blocked = WORK / "blocked.sqlite"
    export_package(GOLDEN, "sqlite", ["148775.SZ"], False, blocked)
    with sqlite3.connect(blocked) as connection:
        connection.execute("UPDATE bonds SET bond_code='HTTPNODM.SZ'")
        for table in ("dm_valuations", "dm_trades", "wind_interbank_daily", "dm_exchange_daily", "historical_outstanding"):
            connection.execute(f"DELETE FROM {table}")
    blocked_paths["sqlite"] = blocked
    blocked_paths["xlsx"] = WORK / "blocked.xlsx"
    export_package(blocked, "xlsx", ["HTTPNODM.SZ"], False, blocked_paths["xlsx"])
    for fmt, path in blocked_paths.items():
        prepared = prepare(f"blocked-{fmt}", empty=True)
        with server(f"blocked-{fmt}", prepared=prepared) as (client, target, _):
            preview, commit = preview_and_commit(client, path)
            emit("PACKAGE_BLOCKED_HTTP", {"format": fmt, "preview": package_summary(preview), "commit": commit})
            assert preview["blocked_new_bonds"][0]["bondCode"] == "HTTPNODM.SZ" and preview["appendable_count"] == 0
            assert commit["inserted_rows"] == 0

    conflict_paths = {"sqlite": WORK / "conflicts.sqlite"}
    export_package(GOLDEN, "sqlite", ["102682614.IB"], False, conflict_paths["sqlite"])
    with sqlite3.connect(GOLDEN) as connection:
        original = connection.execute(
            "SELECT trade_date,clean_price FROM dm_valuations WHERE bond_code='102682614.IB' ORDER BY trade_date LIMIT 68"
        ).fetchall()
    with sqlite3.connect(conflict_paths["sqlite"]) as connection:
        for day, price in original:
            connection.execute("UPDATE dm_valuations SET clean_price=? WHERE bond_code='102682614.IB' AND trade_date=?",
                               ((price or 99) + 0.01, day))
        row = list(connection.execute("SELECT * FROM dm_valuations ORDER BY trade_date DESC LIMIT 1").fetchone())
        row[1] = "2027-03-01"
        connection.execute("INSERT INTO dm_valuations VALUES(?,?,?,?,?,?,?,?,?,?)", row)
    conflict_paths["xlsx"] = WORK / "conflicts.xlsx"
    export_package(conflict_paths["sqlite"], "xlsx", ["102682614.IB"], False, conflict_paths["xlsx"])
    for fmt, path in conflict_paths.items():
        prepared = prepare(f"conflicts-{fmt}")
        with server(f"conflicts-{fmt}", prepared=prepared) as (client, target, _):
            preview, commit = preview_and_commit(client, path)
            assert preview["total_conflicts"] == 68 and len(preview["conflicts_preview"]) == 50 and preview["truncated"]
            with sqlite3.connect(target) as connection:
                restored = connection.execute(
                    "SELECT trade_date,clean_price FROM dm_valuations WHERE bond_code='102682614.IB' ORDER BY trade_date LIMIT 68"
                ).fetchall()
                appended = connection.execute("SELECT count(*) FROM dm_valuations WHERE bond_code='102682614.IB' AND trade_date='2027-03-01'").fetchone()[0]
            assert restored == original and appended == 1 and commit["inserted_rows"] == 1
            emit("PACKAGE_CONFLICT_HTTP", {"format": fmt, "preview": package_summary(preview), "commit": commit,
                                           "original_68_unchanged": restored == original, "new_date_appended": appended})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("stress", "wind", "packages"))
    args = parser.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    {"stress": stress, "wind": wind, "packages": packages}[args.mode]()


if __name__ == "__main__":
    main()
