"""Background executor tests: gap slices, pause boundaries, restart, and no-refetch rules.

The executor is exercised through its real loop. Only the provider is a stand-in — it records
exactly which date ranges were requested, which is the only way to prove "already complete
dates are never re-requested" (a row-count delta alone cannot).
"""
from __future__ import annotations

import json
import shutil
import sqlite3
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


def _provider(record, *, code_prices=None, fail_on=None, auth_on=None):
    """Stand-in provider recording each fetched window and returning one row per weekday."""
    from datetime import date, timedelta

    from backend.app.providers.base import NormalizedBatch

    code_prices = code_prices or {}

    class Recorder:
        driver = "mac_applescript"

        def __init__(self):
            self.calls: list[tuple[str, str, str]] = []

        def fetch(self, params):
            self.calls.append((params["bondCode"], params["start"], params["end"]))
            record.append(params)
            if auth_on and len(record) == auth_on:
                from backend.app.providers.dm_cdp import DMAuthRequiredError
                raise DMAuthRequiredError("CAPTCHA_CHALLENGE")
            if fail_on and fail_on(params):
                raise RuntimeError("upstream failure")
            batch = NormalizedBatch()
            cursor = date.fromisoformat(params["start"])
            while cursor <= date.fromisoformat(params["end"]):
                if cursor.weekday() < 5:
                    day = cursor.isoformat()
                    batch.dm_valuations.append({
                        "bond_code": params["bondCode"], "trade_date": day,
                        "clean_price": code_prices.get(params["bondCode"], 100.0),
                        "valuation_source": "测试估值",
                        "imported_at": "2026-12-15T00:00:00Z",
                    })
                cursor += timedelta(days=1)
            return batch

        def close(self):
            pass

    return Recorder()


def _plan(connection, codes, start, end, mode="DM_ONLY", backfill=False):
    from backend.app.services import import_engine

    bonds = [dict(connection.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone()) for code in codes]
    return import_engine.create_plan(connection, channel_mode=mode, backfill_wind_gaps=backfill,
                                     date_start=start, date_end=end, bonds=bonds)


def _wait(runner, plan_id, statuses, timeout=30.0):
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine

    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        with closing(open_connection(runner.db_path, verify=False)) as db:
            last = import_engine.get_plan(db, plan_id)
        if last["status"] in statuses:
            return last
        time.sleep(0.03)
    raise AssertionError(f"plan stayed {last and last['status']}")


def test_contiguous_ranges_collapse_adjacent_days():
    from backend.app.services.import_runner import contiguous_ranges

    assert contiguous_ranges([]) == []
    assert contiguous_ranges(["2026-12-03"]) == [("2026-12-03", "2026-12-03")]
    assert contiguous_ranges(["2026-12-01", "2026-12-03", "2026-12-02", "2026-12-05"]) == [
        ("2026-12-01", "2026-12-03"),
        ("2026-12-05", "2026-12-05"),
    ]


def test_runner_requests_only_the_gap_and_never_a_whole_window(work_db):
    """A bond with existing valuations in the middle of the range gets two small windows."""
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    with sqlite3.connect(work_db) as db:
        # Pre-fill 2026-12-02 so the gap becomes 12-01 and 12-03..04 (two spans).
        db.execute(
            "INSERT INTO dm_valuations(bond_code,trade_date,clean_price,imported_at) VALUES(?,?,?,?)",
            ("232680045.IB", "2026-12-02", 100.0, "2026-12-15T00:00:00Z"),
        )
        db.commit()
    record: list[dict] = []
    runner = ImportRunner(work_db, provider_factory=lambda plan, offline: _provider(record))
    with closing(open_connection(work_db)) as db:
        plan = _plan(db, ["232680045.IB"], "2026-12-01", "2026-12-04")
    import_engine.start_plan(open_connection(work_db), plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    runner.wait(30)
    finished = _wait(runner, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert finished["status"] == "COMPLETED"
    windows = sorted((call["start"], call["end"]) for call in record)
    assert windows == [("2026-12-01", "2026-12-01"), ("2026-12-03", "2026-12-04")]
    # The pre-filled day was not requested again.
    assert all(not (call["start"] <= "2026-12-02" <= call["end"]) for call in record)


def test_pause_at_bond_boundary_keeps_committed_bonds(work_db):
    """Pausing mid-run stops before the next bond; earlier bonds stay DONE."""
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    codes = ["232680045.IB", "232480007.IB", "102682614.IB"]
    gate = {"release": False, "seen": 0}

    class Gated:
        driver = "none"

        def fetch(self, params):
            gate["seen"] += 1
            while not gate["release"]:
                time.sleep(0.02)
            from backend.app.providers.base import NormalizedBatch
            return NormalizedBatch(dm_valuations=[{
                "bond_code": params["bondCode"], "trade_date": "2026-12-01",
                "valuation_source": "测试估值", "imported_at": "2026-12-15T00:00:00Z"}])

        def close(self):
            pass

    runner = ImportRunner(work_db, provider_factory=lambda plan, offline: Gated())
    with closing(open_connection(work_db)) as db:
        plan = _plan(db, codes, "2026-12-01", "2026-12-01")
        import_engine.start_plan(db, plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    # Wait until the loop is inside the first bond, then request a pause and release it.
    deadline = time.monotonic() + 20
    while gate["seen"] == 0 and time.monotonic() < deadline:
        time.sleep(0.02)
    with closing(open_connection(work_db)) as db:
        import_engine.pause_plan(db, plan["plan_id"], "PAUSED_USER")
    gate["release"] = True
    runner.wait(30)
    with closing(open_connection(work_db)) as db:
        paused = import_engine.get_plan(db, plan["plan_id"])
    assert paused["status"] == "PAUSED_USER"
    statuses = {item["bond_code"]: item["status"] for item in paused["items"]}
    # The bond that was in flight completed; the rest never started.
    assert list(statuses.values()).count("DONE") == 1
    assert list(statuses.values()).count("PENDING") == 2
    # Release the lock for the fixture's next user.
    with closing(open_connection(work_db)) as db:
        import_engine.abandon_plan(db, plan["plan_id"])


def test_dm_auth_challenge_pauses_as_captcha_and_leaves_the_bond_pending(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    record: list[dict] = []
    provider = _provider(record, auth_on=2)
    runner = ImportRunner(work_db, provider_factory=lambda plan, offline: provider)
    with closing(open_connection(work_db)) as db:
        plan = _plan(db, ["232680045.IB", "232480007.IB"], "2026-12-01", "2026-12-01")
        import_engine.start_plan(db, plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    runner.wait(30)
    paused = _wait(runner, plan["plan_id"], {"PAUSED_CAPTCHA", "PAUSED_USER"})
    assert paused["status"] == "PAUSED_CAPTCHA"
    statuses = {item["bond_code"]: item["status"] for item in paused["items"]}
    assert sorted(statuses.values()) == ["DONE", "PENDING"]


def test_per_bond_failure_continues_and_holds_the_lock(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    record: list[dict] = []

    def fail_on(params):
        return params["bondCode"] == "232480007.IB"

    runner = ImportRunner(work_db, provider_factory=lambda plan, offline: _provider(record, fail_on=fail_on))
    with closing(open_connection(work_db)) as db:
        plan = _plan(db, ["232680045.IB", "232480007.IB", "102682614.IB"], "2026-12-01", "2026-12-01")
        import_engine.start_plan(db, plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    runner.wait(30)
    finished = _wait(runner, plan["plan_id"], {"PAUSED_USER", "COMPLETED"})
    assert finished["status"] == "PAUSED_USER"
    statuses = {item["bond_code"]: item["status"] for item in finished["items"]}
    assert statuses["232680045.IB"] == "DONE"
    assert statuses["232480007.IB"] == "FAILED"
    assert statuses["102682614.IB"] == "DONE"

    # "Only retry failed" re-runs just the failed bond.
    record.clear()
    runner._provider_factory = lambda plan, offline: _provider(record)
    with closing(open_connection(work_db)) as db:
        assert import_engine.retry_failed_items(db, plan["plan_id"]) == 1
    runner.dispatch(plan["plan_id"])
    runner.wait(30)
    retried = _wait(runner, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert retried["status"] == "COMPLETED"
    assert [call["bondCode"] for call in record] == ["232480007.IB"]


def test_second_dispatch_never_starts_a_competing_loop(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    record: list[dict] = []

    class Slow:
        driver = "none"

        def fetch(self, params):
            time.sleep(0.4)
            from backend.app.providers.base import NormalizedBatch
            return NormalizedBatch()

        def close(self):
            pass

    runner = ImportRunner(work_db, provider_factory=lambda plan, offline: Slow())
    with closing(open_connection(work_db)) as db:
        plan = _plan(db, ["232680045.IB"], "2026-12-01", "2026-12-01")
        import_engine.start_plan(db, plan["plan_id"])
    first = runner.dispatch(plan["plan_id"])
    second = runner.dispatch(plan["plan_id"])
    assert first["accepted"] is True
    assert second["accepted"] is False and second["reason"] == "ALREADY_RUNNING"
    runner.wait(30)


def test_restart_mid_plan_only_processes_the_remaining_bonds(work_db):
    """Simulates a force quit: recover_interrupted + a fresh runner continues at bond 3/5."""
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    codes = ["232680045.IB", "232480007.IB", "102682614.IB", "240531.SH", "149358.SZ"]
    with closing(open_connection(work_db)) as db:
        plan = _plan(db, codes, "2026-12-01", "2026-12-01")
        import_engine.start_plan(db, plan["plan_id"])
        with db:
            db.execute("UPDATE import_plan_items SET status='DONE' WHERE plan_id=? AND bond_code IN (?,?)",
                       (plan["plan_id"], codes[0], codes[1]))
            db.execute("UPDATE import_plan_items SET status='RUNNING' WHERE plan_id=? AND bond_code=?",
                       (plan["plan_id"], codes[2]))
            db.execute("UPDATE import_plans SET completed_bonds=2 WHERE plan_id=?", (plan["plan_id"],))
        import_engine.recover_interrupted(db)
        recovered = import_engine.get_plan(db, plan["plan_id"])
    assert recovered["status"] == "PAUSED_USER"
    statuses = {item["bond_code"]: item["status"] for item in recovered["items"]}
    assert statuses[codes[0]] == statuses[codes[1]] == "DONE"
    assert statuses[codes[2]] == "PENDING"

    record: list[dict] = []
    runner = ImportRunner(work_db, provider_factory=lambda plan, offline: _provider(record))
    with closing(open_connection(work_db)) as db:
        import_engine.resume_plan(db, plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    runner.wait(30)
    finished = _wait(runner, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert finished["status"] == "COMPLETED"
    # Exactly the three uncommitted bonds were requested (items run in bond_code order).
    assert sorted(call["bondCode"] for call in record) == sorted(codes[2:])


def test_empty_batch_for_a_known_gap_is_a_failure_not_done(work_db):
    """A provider that returns nothing for a real gap must not be recorded as DONE."""
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    class Empty:
        driver = "none"

        def fetch(self, params):
            from backend.app.providers.base import NormalizedBatch
            return NormalizedBatch()

        def close(self):
            pass

    runner = ImportRunner(work_db, provider_factory=lambda plan, offline: Empty())
    with closing(open_connection(work_db)) as db:
        plan = _plan(db, ["232680045.IB"], "2026-12-01", "2026-12-01")
        import_engine.start_plan(db, plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    runner.wait(30)
    finished = _wait(runner, plan["plan_id"], {"PAUSED_USER", "COMPLETED"})
    assert finished["status"] == "PAUSED_USER"
    item = finished["items"][0]
    assert item["status"] == "FAILED"
    assert "EMPTY_BATCH_FOR_GAP" in (item["error_message"] or "")


def test_dm_only_never_builds_a_wind_provider(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    record: list[dict] = []

    def no_wind():
        raise AssertionError("DM_ONLY must not construct a Wind provider")

    runner = ImportRunner(work_db, provider_factory=lambda plan, offline: _provider(record),
                          wind_factory=no_wind)
    with closing(open_connection(work_db)) as db:
        plan = _plan(db, ["232680045.IB"], "2026-12-01", "2026-12-01", mode="DM_ONLY")
        import_engine.start_plan(db, plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    runner.wait(30)
    assert _wait(runner, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})["status"] == "COMPLETED"


def test_gap_closed_before_execution_becomes_skipped_and_plan_completes(work_db):
    """The reported bug: item was claimed RUNNING, recheck found SKIP, left RUNNING."""
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    row = "232680045.IB"
    # Plan first (PENDING), then fill the gap before dispatch.
    with closing(open_connection(work_db)) as db:
        plan = _plan(db, [row], "2026-12-02", "2026-12-02")
        assert plan["items"][0]["status"] == "PENDING"
        db.execute("INSERT INTO dm_valuations(bond_code,trade_date,clean_price,imported_at) VALUES(?,?,?,?)",
                   (row, "2026-12-02", 100.0, "2026-12-15T00:00:00Z"))
        db.commit()
        import_engine.start_plan(db, plan["plan_id"])
    calls = []
    class Never:
        driver = "none"
        def fetch(self, params):
            calls.append(params); raise AssertionError("SKIP must not call provider")
        def close(self): pass
    runner = ImportRunner(work_db, provider_factory=lambda p, o: Never())
    runner.dispatch(plan["plan_id"])
    runner.wait(30)
    finished = _wait(runner, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert finished["status"] == "COMPLETED", finished
    assert finished["items"][0]["status"] == "SKIPPED"
    assert finished["completed_bonds"] == 1
    assert calls == []


def test_abandon_blocks_late_provider_commit_and_errors(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    from backend.app.providers.base import NormalizedBatch
    started = {"flag": False}
    class Slow:
        driver = "none"
        def fetch(self, params):
            started["flag"] = True
            import time as _t
            for _ in range(60):
                with sqlite3.connect(work_db) as db:
                    if db.execute("SELECT status FROM import_plans").fetchone()[0] == "ABANDONED":
                        break
                _t.sleep(0.02)
            raise RuntimeError("late provider failure")
        def close(self): pass
    runner = ImportRunner(work_db, provider_factory=lambda p, o: Slow())
    with closing(open_connection(work_db)) as db:
        plan = _plan(db, ["232680045.IB"], "2026-12-01", "2026-12-01")
        import_engine.start_plan(db, plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    for _ in range(200):
        if started["flag"]: break
        import time as _t; _t.sleep(0.01)
    with closing(open_connection(work_db)) as db:
        from fastapi import HTTPException
        import_engine.abandon_plan(db, plan["plan_id"])
    runner.wait(30)
    with closing(open_connection(work_db)) as db:
        final = import_engine.get_plan(db, plan["plan_id"])
    assert final["status"] == "ABANDONED"
    assert final["items"][0]["status"] != "FAILED"  # no late state write after abandon


def test_master_only_provider_response_fails_bond_not_done(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    class ShellOnly:
        driver = "none"
        def fetch(self, params):
            return NormalizedBatch(bonds=[{"bond_code": params["bondCode"], "short_name": "壳",
                                           "issuer": "壳", "market": "IB", "issue_method": None,
                                           "updated_at": "t"}])
        def close(self): pass
    runner = ImportRunner(work_db, provider_factory=lambda p, o: ShellOnly())
    with closing(open_connection(work_db)) as db:
        plan = _plan(db, ["232680045.IB"], "2026-12-01", "2026-12-01")
        import_engine.start_plan(db, plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    runner.wait(30)
    finished = _wait(runner, plan["plan_id"], {"PAUSED_USER", "COMPLETED"})
    assert finished["status"] == "PAUSED_USER"
    assert finished["items"][0]["status"] == "FAILED"


def test_dm_only_asks_wind_sources_independently_and_skips_exchange_ib(work_db):
    """A balance gap must not re-fetch already-answered interbank quotes; exchange bonds
    never request interbank quotes."""
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    # Prepare an IB bond with one day's interbank quote already OK but balance missing.
    code = "232680045.IB"
    day = "2026-12-02"
    with sqlite3.connect(work_db) as db:
        db.execute("DELETE FROM wind_interbank_daily WHERE bond_code=? AND trade_date=?", (code, day))
        db.execute("DELETE FROM historical_outstanding WHERE bond_code=? AND trade_date=?", (code, day))
        db.execute("INSERT INTO wind_interbank_daily(bond_code,trade_date,fetch_status,avg_clean_price,face_volume_wan,amount_wan,source_label,imported_at) "
                   "VALUES(?,?,?,?,?,?,?,?)", (code, day, 'OK', 100.0, 10.0, 10.0, 'Wind Excel', 't'))
        db.commit()
    calls = []
    class Wind:
        driver = "mac_applescript"
        def check_health(self):
            from backend.app.providers.base import ProviderHealth
            return ProviderHealth(available=True, driver="mac_applescript", detail="ok")
        def fetch(self, params):
            calls.append((params.get("kind"), params.get("dates")))
            batch = NormalizedBatch()
            if params.get("kind") == "balance":
                batch.historical_outstanding.append({"bond_code": code, "trade_date": day,
                    "outstanding_wan": 3000000.0, "is_approx": 0, "source_label": "Wind Excel",
                    "imported_at": "t"})
            return batch
        def close(self): pass
    record=[]
    runner = ImportRunner(work_db, provider_factory=lambda p, o: _provider(record),
                          wind_factory=lambda: Wind())
    with closing(open_connection(work_db)) as db:
        plan = _plan(db, [code], day, day, mode="DM_WIND", backfill=True)
        import_engine.start_plan(db, plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    runner.wait(30)
    finished = _wait(runner, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert finished["status"] == "COMPLETED", finished
    assert all(kind == "balance" for kind, _ in calls), calls
    assert any(dates == [day] for _, dates in calls)


def test_exchange_bond_never_requests_interbank_wind(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner

    code = "240531.SH"; day = "2026-12-02"
    calls = []
    class Wind:
        driver = "mac_applescript"
        def check_health(self):
            from backend.app.providers.base import ProviderHealth
            return ProviderHealth(available=True, driver="mac_applescript", detail="ok")
        def fetch(self, params):
            calls.append(params.get("kind"))
            batch = NormalizedBatch()
            if params.get("kind") == "balance":
                batch.historical_outstanding.append({"bond_code": code, "trade_date": day,
                    "outstanding_wan": 1000000.0, "is_approx": 0, "source_label": "Wind Excel",
                    "imported_at": "t"})
            return batch
        def close(self): pass
    record = []
    runner = ImportRunner(work_db, provider_factory=lambda p, o: _provider(record),
                          wind_factory=lambda: Wind())
    with sqlite3.connect(work_db) as db:
        db.execute("DELETE FROM historical_outstanding WHERE bond_code=? AND trade_date=?", (code, day))
        db.execute("DELETE FROM dm_valuations WHERE bond_code=? AND trade_date=?", (code, day))
        db.commit()
    with closing(open_connection(work_db)) as db:
        plan = _plan(db, [code], day, day, mode="DM_WIND", backfill=True)
        import_engine.start_plan(db, plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    runner.wait(30)
    finished = _wait(runner, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert finished["status"] == "COMPLETED", finished
    assert calls and all(kind == "balance" for kind in calls)
