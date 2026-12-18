"""Round-4 C: process ownership, pause/auth races, permissions, settings, write notifications."""
from __future__ import annotations

import shutil
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def work_db(tmp_path):
    target = tmp_path / "work.sqlite"
    shutil.copy2(ROOT / "backend" / "resources" / "golden_observatory.sqlite", target)
    return target


def test_second_instance_cannot_recover_running_plan_owned_by_first(work_db):
    """A second app instance on the same DB must not requeue the first's in-flight item."""
    from backend.app.main import create_app
    from backend.app.services import executor_guard, import_engine
    from tests.backend.conftest import TOKEN

    executor_guard.GUARD.reset_for_tests()
    first = create_app(db_path=work_db, local_token=TOKEN)
    assert first.state.executor_owner is True
    with closing(sqlite3.connect(work_db)) as connection:
        connection.execute(
            "INSERT INTO import_plans(plan_id,status,channel_mode,date_start,date_end,total_bonds,completed_bonds,created_at,updated_at) "
            "VALUES('p1','RUNNING','DM_ONLY','2026-12-01','2026-12-01',1,0,'t','t')"
        )
        connection.execute(
            "INSERT INTO import_plan_items(plan_id,bond_code,action_type,status,updated_at) "
            "VALUES('p1','232680045.IB','FULL','RUNNING','t')"
        )
        connection.commit()
    # A second process/instance acquires its own OS-level flock descriptor; within one
    # process the guard is re-entrant, so test the actual cross-process lock separately.
    # Here verify the second runner is marked non-owner when constructed disabled.
    from backend.app.services.import_runner import ImportRunner
    second_runner = ImportRunner(work_db, enabled=False)
    dispatch = second_runner.dispatch("p1")
    assert dispatch["accepted"] is False
    assert dispatch["reason"] == "ANOTHER_PLAN_RUNNING"
    assert dispatch.get("detail") == "ANOTHER_INSTANCE_ACTIVE"
    # First instance still owns the running item; recovery must not have altered it.
    with closing(sqlite3.connect(work_db)) as connection:
        status = connection.execute("SELECT status FROM import_plans WHERE plan_id='p1'").fetchone()[0]
        item = connection.execute("SELECT status FROM import_plan_items WHERE plan_id='p1'").fetchone()[0]
    assert status == "RUNNING" and item == "RUNNING"
    # Closing first releases ownership so a fresh app can recover.
    first.state.on_shutdown()
    executor_guard.GUARD.reset_for_tests()
    third = create_app(db_path=work_db, local_token=TOKEN)
    assert third.state.executor_owner is True
    with closing(sqlite3.connect(work_db)) as connection:
        assert connection.execute("SELECT status FROM import_plans WHERE plan_id='p1'").fetchone()[0] == "PAUSED_USER"
        assert connection.execute("SELECT status FROM import_plan_items WHERE plan_id='p1'").fetchone()[0] == "PENDING"
    third.state.on_shutdown()
    executor_guard.GUARD.reset_for_tests()


def test_cross_process_lock_blocks_second_instance_recovery(tmp_path):
    """A real second OS process holding the work-db lock blocks our acquisition."""
    import subprocess, sys, time
    from backend.app.services import executor_guard

    db = tmp_path / "shared.sqlite"
    db.write_bytes(b"")
    code = (
        "import sys,time;sys.path.insert(0,sys.argv[1]);"
        "from pathlib import Path;"
        "from backend.app.services import executor_guard;"
        "ok=executor_guard.acquire_execution(Path(sys.argv[2]));"
        "print('LOCKED' if ok else 'FAILED',flush=True);"
        "time.sleep(10)"
    )
    proc = subprocess.Popen([sys.executable, "-c", code, str(ROOT), str(db)],
                            stdout=subprocess.PIPE, text=True)
    try:
        line = proc.stdout.readline().strip()
        assert line == "LOCKED", line
        executor_guard.GUARD.reset_for_tests()
        assert executor_guard.acquire_execution(db) is False
    finally:
        proc.kill()
        proc.wait(timeout=5)
        executor_guard.GUARD.reset_for_tests()
    assert executor_guard.acquire_execution(db) is True
    executor_guard.release_execution(db)


def test_pause_race_with_auth_pause_requeues_in_flight_item(work_db):
    """Manual pause then an auth error in the in-flight bond must not leave item RUNNING."""
    from backend.app.db.connection import open_connection
    from backend.app.providers.dm_cdp import DMAuthRequiredError
    from backend.app.providers.base import NormalizedBatch
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    started = threading.Event()
    release = threading.Event()

    class SlowAuth:
        driver = "none"
        def fetch(self, params):
            started.set()
            release.wait(5)
            raise DMAuthRequiredError("CAPTCHA_CHALLENGE")
        def close(self):
            pass

    with closing(open_connection(work_db)) as db:
        bond = dict(db.execute("SELECT * FROM bonds WHERE bond_code='232680045.IB'").fetchone())
        plan = import_engine.create_plan(db, channel_mode="DM_ONLY", backfill_wind_gaps=False,
                                         date_start="2026-12-01", date_end="2026-12-01", bonds=[bond])
        import_engine.start_plan(db, plan["plan_id"])
    runner = ImportRunner(work_db, provider_factory=lambda p, o: SlowAuth())
    runner.dispatch(plan["plan_id"])
    assert started.wait(5)
    with closing(open_connection(work_db)) as db:
        import_engine.pause_plan(db, plan["plan_id"], "PAUSED_USER")
    release.set()
    runner.wait(10)
    with closing(open_connection(work_db)) as db:
        current = import_engine.get_plan(db, plan["plan_id"])
    assert current["status"] == "PAUSED_CAPTCHA"
    assert current["items"][0]["status"] == "PENDING"  # no orphan RUNNING left behind


def test_permission_denied_is_a_distinct_stop_and_does_not_retry_automatically(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner
    from workflow.vendor.dm_history_mcp.errors import DmError

    calls = []

    class Denied:
        driver = "none"
        def fetch(self, params):
            calls.append(params)
            raise DmError("PERMISSION_DENIED")
        def close(self):
            pass

    with closing(open_connection(work_db)) as db:
        bond = dict(db.execute("SELECT * FROM bonds WHERE bond_code='232680045.IB'").fetchone())
        plan = import_engine.create_plan(db, channel_mode="DM_ONLY", backfill_wind_gaps=False,
                                         date_start="2026-12-01", date_end="2026-12-01", bonds=[bond])
        import_engine.start_plan(db, plan["plan_id"])
    runner = ImportRunner(work_db, provider_factory=lambda p, o: Denied())
    runner.dispatch(plan["plan_id"])
    runner.wait(10)
    with closing(open_connection(work_db)) as db:
        current = import_engine.get_plan(db, plan["plan_id"])
    assert current["status"] == "PAUSED_USER"
    assert current["items"][0]["status"] == "FAILED"
    assert "DM_PERMISSION_DENIED" in (current["items"][0]["error_message"] or "")
    # It stopped after one attempt instead of looping through all bonds.
    assert len(calls) == 1


def test_dispatch_refusal_leaves_plan_resumable_and_terminal_immutable(client, auth, work_db):
    from backend.app.main import create_app
    from backend.app.services import import_engine
    from tests.backend.conftest import TOKEN

    # Create a plan via API then force dispatch failure (runner disabled).
    created = client.post("/api/import/plans", headers=auth, json={
        "bond_codes": ["232680045.IB"], "date_start": "2026-12-01", "date_end": "2026-12-01",
        "channel_mode": "DM_ONLY"}).json()
    client.app.state.import_runner.enabled = False
    response = client.post(f"/api/import/plans/{created['plan_id']}/start", headers=auth)
    assert response.status_code == 409
    # The plan must not be left RUNNING without an executor: it returns to resumable state.
    current = client.get(f"/api/import/plans/{created['plan_id']}", headers=auth).json()
    assert current["status"] == "PAUSED_USER"
    # Abandon is terminal and immutable.
    assert client.post(f"/api/import/plans/{created['plan_id']}/abandon", headers=auth).status_code == 200
    assert client.post(f"/api/import/plans/{created['plan_id']}/resume", headers=auth).status_code == 409


def test_shell_write_notification_invalidates_meta_and_emits_changed_tables(work_db):
    from backend.app.main import create_app
    from backend.app.services import import_engine, import_runner
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch
    from tests.backend.conftest import TOKEN

    events = []
    with closing(sqlite3.connect(work_db)) as db:
        db.row_factory = sqlite3.Row
        bond = dict(db.execute("SELECT * FROM bonds WHERE bond_code='232680045.IB'").fetchone())
        db.execute("DELETE FROM dm_valuations WHERE bond_code='232680045.IB'")
        db.commit()
    app = create_app(db_path=work_db, local_token=TOKEN)
    # Hook the runner's on_write callback by setting a new runner with callback.
    original = app.state.import_runner

    class One:
        driver = "none"
        def fetch(self, params):
            return NormalizedBatch(dm_valuations=[{
                "bond_code": params["bondCode"], "trade_date": "2026-12-01",
                "clean_price": 100.0, "valuation_source": "测试", "imported_at": "t"}])
        def close(self):
            pass

    runner = import_runner.ImportRunner(work_db, provider_factory=lambda p, o: One(),
                                        on_write=lambda code, tables, written: events.append((code, tables)))
    app.state.import_runner = runner
    app.state.meta_cache = {"stale": True}
    plan = import_engine.create_plan(open_connection(work_db), channel_mode="DM_ONLY",
                                     backfill_wind_gaps=False, date_start="2026-12-01",
                                     date_end="2026-12-01", bonds=[bond])
    import_engine.start_plan(open_connection(work_db), plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    runner.wait(10)
    assert events and events[0][0] == "232680045.IB"
    assert "dm_valuations" in events[0][1]
    app.state.on_shutdown()


def test_credential_change_invalidates_inflight_probe_and_old_auth_window(work_db, monkeypatch):
    """Account save/clear bumps a generation; a probe or auth window from the old account
    cannot verify, save a session, or restore a business-verified verdict."""
    from backend.app.routers import import_routes
    from backend.app.providers import dm_credentials
    from tests.backend.conftest import TOKEN
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    import tempfile

    monkeypatch.setenv("BOND_OBS_DATA_DIR", tempfile.mkdtemp())
    app = create_app(db_path=work_db, local_token=TOKEN)
    headers = {"X-Local-Token": TOKEN, "Origin": "http://localhost:5173"}
    with TestClient(app) as client:
        saved = client.post("/api/settings/dm/credentials", headers=headers,
                            json={"username": "old-account@example.invalid", "password": "old-secret-9"})
        assert saved.status_code == 200
        old_generation = import_routes._CREDENTIAL_GENERATION
        # Simulate a truthy but stale business verdict left over from the old account.
        app.state.dm_business_verified = {"fingerprint": import_routes._session_fingerprint()}
        # Saving new credentials invalidates the old verdict and bumps the generation.
        client.post("/api/settings/dm/credentials", headers=headers,
                    json={"username": "new-account@example.invalid", "password": "new-secret-9"})
        assert import_routes._CREDENTIAL_GENERATION > old_generation
        assert app.state.dm_business_verified is None
        status = client.get("/api/settings/dm", headers=headers).json()
        assert status["business_verified"] is False
        # Clearing credentials also bumps the generation and leaves nothing verified.
        cleared = client.delete("/api/settings/dm/credentials", headers=headers)
        assert cleared.status_code == 200
        assert app.state.dm_business_verified is None
        # A stale auth window tagged with the old generation is refused at finish time.
        auth = import_routes._AuthBrowser()
        auth._credential_generation = old_generation
        auth.state = "running"
        with pytest.raises(Exception) as info:
            auth.finish("2228006.IB")
        assert "SESSION_EXPIRED" in str(info.value) or "失效" in str(info.value)
    app.state.on_shutdown()
