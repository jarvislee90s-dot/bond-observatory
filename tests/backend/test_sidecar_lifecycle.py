from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from backend.app.db.bootstrap import bootstrap_cold_start


ROOT = Path(__file__).resolve().parents[2]
RESOURCES = ROOT / "backend" / "resources"


def test_cold_start_copies_golden_db_atomically(tmp_path, monkeypatch):
    frozen = tmp_path / "frozen"
    resources = frozen / "resources"
    resources.mkdir(parents=True)
    for name in ("golden_observatory.sqlite", "golden_observatory.sqlite.sha256", "golden_manifest.json", "fallback_calendar.json", "schema.sql"):
        shutil.copy2(RESOURCES / name, resources / name)
    monkeypatch.setattr(sys, "_MEIPASS", str(frozen), raising=False)
    data = tmp_path / "cold-data"
    monkeypatch.setenv("BOND_OBS_DATA_DIR", str(data))
    source_sha = hashlib.sha256((RESOURCES / "golden_observatory.sqlite").read_bytes()).hexdigest()
    target = bootstrap_cold_start()
    # WAL enablement changes file bytes, so do not compare raw sha of the
    # target against the source; compare logical contents instead, and
    # verify the (read-only) source fixture hash is unchanged.
    assert hashlib.sha256((RESOURCES / "golden_observatory.sqlite").read_bytes()).hexdigest() == source_sha
    assert not list(data.glob("*.tmp"))
    golden = sqlite3.connect(f"file:{RESOURCES / 'golden_observatory.sqlite'}?mode=ro", uri=True)
    with sqlite3.connect(target) as connection:
        assert connection.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        for table in ("bonds", "dm_trades", "dm_valuations", "wind_interbank_daily",
                      "dm_exchange_daily", "historical_outstanding", "market_calendar",
                      "curve_registry", "benchmark_curves"):
            assert connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] ==                    golden.execute(f"SELECT count(*) FROM {table}").fetchone()[0], table
    golden.close()


def _free_port():
    with socket.socket() as stream:
        stream.bind(("127.0.0.1", 0))
        return stream.getsockname()[1]


@pytest.mark.skipif(not os.environ.get("BOND_OBS_SIDECAR_BIN"), reason="Build PyInstaller sidecar and set BOND_OBS_SIDECAR_BIN")
def test_sidecar_dynamic_port_health_and_graceful_shutdown(tmp_path):
    binary = Path(os.environ["BOND_OBS_SIDECAR_BIN"]).resolve()
    assert binary.is_file(), binary
    data = tmp_path / "sidecar-data"
    for restart in range(3):
        port = _free_port()
        token = secrets.token_hex(32)
        environment = os.environ.copy()
        environment.update({"BOND_OBS_DATA_DIR": str(data), "BOND_OBS_PORT": str(port), "BOND_OBS_TOKEN": token})
        process = subprocess.Popen([str(binary)], env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=(os.name != "nt"))
        started = time.perf_counter()
        try:
            while True:
                if process.poll() is not None:
                    raise AssertionError(f"Sidecar exited early: {process.communicate()}")
                try:
                    response = httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=0.15, trust_env=False)
                    if response.status_code == 200:
                        assert response.json()["bond_count"] == 24
                        break
                except httpx.HTTPError:
                    pass
                if time.perf_counter() - started >= 5:
                    raise AssertionError("Sidecar health took longer than 5 seconds")
                time.sleep(0.05)
            assert token not in " ".join(process.args)
            response = httpx.post(f"http://127.0.0.1:{port}/api/shutdown", headers={"X-Local-Token": token, "Origin": "tauri://localhost"}, timeout=1, trust_env=False)
            assert response.status_code == 200, response.text
            assert response.json() == {"status": "shutting_down"}
            returncode = process.wait(timeout=2)
            assert returncode == 0
            stdout, stderr = process.communicate(timeout=0.1)
            assert "database is locked" not in (stdout + stderr).lower()
        finally:
            if process.poll() is None:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
                else:
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=2)
