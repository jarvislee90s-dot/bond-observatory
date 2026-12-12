"""Concurrent cold-start counterexample: parallel bootstrap on one fresh dir."""
from __future__ import annotations

import hashlib
import sqlite3
import threading

import pytest

from backend.app.db.bootstrap import bootstrap_cold_start
from tests.backend.conftest import GOLDEN


def test_cold_start_concurrent_same_dir_all_succeed_and_valid(tmp_path):
    data_dir = tmp_path / "cold"
    data_dir.mkdir()
    errors, results = [], []
    barrier = threading.Barrier(8)

    def worker():
        try:
            barrier.wait(timeout=10)
            results.append(bootstrap_cold_start(data_dir))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads: t.start()
    for t in threads: t.join(timeout=30)
    assert not errors, errors
    assert len(results) == 8
    target = data_dir / "observatory_v2.sqlite"
    assert all(r == target for r in results)
    assert hashlib.sha256(target.read_bytes()).hexdigest() == hashlib.sha256(GOLDEN.read_bytes()).hexdigest()
    conn = sqlite3.connect(target)
    assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    assert not list(data_dir.glob("*.tmp")), list(data_dir.glob("*.tmp"))
    conn.close()


def test_cold_start_enables_wal_and_persists_write(tmp_path):
    data_dir = tmp_path / "wal-data"; data_dir.mkdir()
    db = bootstrap_cold_start(data_dir)
    conn = sqlite3.connect(db)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.execute("INSERT INTO schema_meta(key,value,updated_at) VALUES('review_marker','ok',?)",
                 ("2026-12-12T00:00:00Z",))
    conn.commit(); conn.close()
    bootstrap_cold_start(data_dir)
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT value FROM schema_meta WHERE key='review_marker'").fetchone()[0] == "ok"
    assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    conn.close()
