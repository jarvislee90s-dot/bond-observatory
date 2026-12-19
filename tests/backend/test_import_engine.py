from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest


BOND = {
    "bond_code": "232680045.IB",
    "short_name": "26中行二级资本债03BC",
    "issuer": "中国银行股份有限公司",
    "market": "IB",
    "updated_at": "2026-12-14T00:00:00Z",
}


def _batch(code="232680045.IB", day="2026-06-01", price=100.1):
    from backend.app.providers.base import NormalizedBatch

    return NormalizedBatch(
        bonds=[dict(BOND, bond_code=code)],
        dm_valuations=[{
            "bond_code": code, "trade_date": day, "clean_price": price, "ytm_pct": 1.5,
            "yte_pct": None, "tenor_years": 1.0, "tenor_source": "DM",
            "valuation_source": "DM 中债独立估值", "source_json": None,
            "imported_at": "2026-12-14T00:00:00Z",
        }],
    )


def _plan(connection, codes=None, start="2026-01-01", end="2026-12-31"):
    from backend.app.services import import_engine

    codes = codes or ["232680045.IB"]
    bonds = [dict(connection.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone()) for code in codes]
    return import_engine.create_plan(
        connection, channel_mode="DM_ONLY", backfill_wind_gaps=False,
        date_start=start, date_end=end, bonds=bonds,
    )


def test_second_active_plan_is_rejected(golden_db):
    """The schema's partial unique index must be surfaced as a clean conflict."""
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine

    with closing(open_connection(golden_db)) as db:
        plan = _plan(db)
        # A DRAFT already owns the "one open plan" slot.
        with pytest.raises(import_engine.PlanConflictError):
            _plan(db)
        import_engine.start_plan(db, plan["plan_id"])
        with pytest.raises(import_engine.PlanConflictError):
            _plan(db)
        # Abandoning releases the lock so a new plan is allowed.
        import_engine.abandon_plan(db, plan["plan_id"])
        _plan(db)


def test_draft_is_recoverable_and_blocks_a_second_plan(golden_db):
    """A plan confirmed but not started must survive a window close (batch A)."""
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine

    with closing(open_connection(golden_db)) as db:
        draft = _plan(db)
        assert draft["status"] == "DRAFT"
        found = import_engine.active_plan(db)
        assert found["plan_id"] == draft["plan_id"]
        with pytest.raises(import_engine.PlanConflictError):
            _plan(db)
        started = import_engine.start_plan(db, draft["plan_id"])
        assert started["status"] == "RUNNING"
        import_engine.abandon_plan(db, draft["plan_id"])
        assert import_engine.active_plan(db) is None


def test_two_connections_cannot_both_create_a_draft(golden_db):
    """Two independent connections must not both persist a DRAFT."""
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine

    first = open_connection(golden_db)
    second = open_connection(golden_db)
    try:
        created = _plan(first)
        with pytest.raises(import_engine.PlanConflictError):
            _plan(second)
        assert second.execute("SELECT count(*) FROM import_plans").fetchone()[0] == 1
        assert import_engine.get_plan(second, created["plan_id"])["status"] == "DRAFT"
    finally:
        first.close()
        second.close()


def test_terminal_plan_cannot_be_paused_or_abandoned(golden_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine

    with closing(open_connection(golden_db)) as db:
        plan = _plan(db)
        import_engine.start_plan(db, plan["plan_id"])
        import_engine.commit_bond(db, plan["plan_id"], "232680045.IB", _batch())
        finished = import_engine.finish_plan(db, plan["plan_id"])
        assert finished["status"] == "COMPLETED"
        with pytest.raises(import_engine.PlanStateError):
            import_engine.pause_plan(db, plan["plan_id"], "PAUSED_USER")
        with pytest.raises(import_engine.PlanStateError):
            import_engine.abandon_plan(db, plan["plan_id"])
        with pytest.raises(import_engine.PlanStateError):
            import_engine.retry_failed_items(db, plan["plan_id"])
        # The completion record is untouched, and the lock is free for the next batch.
        assert import_engine.get_plan(db, plan["plan_id"])["status"] == "COMPLETED"
        _plan(db)


def test_restart_recovery_parks_running_plans_and_requeues_items(golden_db):
    """A killed process leaves RUNNING; startup recovery must make it resumable, not dead."""
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine

    with closing(open_connection(golden_db)) as db:
        with db:
            db.execute(
                "INSERT INTO import_plans(plan_id,status,channel_mode,date_start,date_end,total_bonds,completed_bonds,created_at,updated_at) "
                "VALUES('p','RUNNING','DM_ONLY','2026-01-05','2026-01-05',2,1,'t','t')"
            )
            db.executemany(
                "INSERT INTO import_plan_items(plan_id,bond_code,action_type,status,updated_at) VALUES('p',?,'FULL',?,'t')",
                [("A.IB", "DONE"), ("B.IB", "RUNNING")],
            )
        import_engine.recover_interrupted(db)
        import_engine.recover_interrupted(db)  # idempotent
        row = db.execute("SELECT status,completed_bonds FROM import_plans WHERE plan_id='p'").fetchone()
        assert tuple(row) == ("PAUSED_USER", 1)
        items = dict(db.execute("SELECT bond_code,status FROM import_plan_items WHERE plan_id='p'"))
        assert items == {"A.IB": "DONE", "B.IB": "PENDING"}


def test_commit_bond_is_atomic_and_idempotent(golden_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine

    with closing(open_connection(golden_db)) as db:
        plan = _plan(db)
        import_engine.start_plan(db, plan["plan_id"])
        # The isolated fixture copy is a DRAFT-free database: delete the sample valuations for
        # this bond so the insert count is unambiguous.
        db.execute("DELETE FROM dm_valuations WHERE bond_code='232680045.IB'")
        db.commit()

        written = import_engine.commit_bond(db, plan["plan_id"], "232680045.IB", _batch())
        assert written["dm_valuations"] == 1
        after_first = db.execute("SELECT count(*) FROM dm_valuations WHERE bond_code='232680045.IB'").fetchone()[0]
        # The item is DONE, so a second commit is a stale write and must be refused rather
        # than silently re-running (the plan requires a PENDING re-check inside the lock).
        with pytest.raises(import_engine.PlanStateError):
            import_engine.commit_bond(db, plan["plan_id"], "232680045.IB", _batch())
        after_second = db.execute("SELECT count(*) FROM dm_valuations WHERE bond_code='232680045.IB'").fetchone()[0]
        assert after_first == after_second == 1
        # Data-level idempotence: the same batch applied again adds no rows.
        again = import_engine.apply_batch(db, _batch())
        db.commit()
        assert again["dm_valuations"] == 0
        assert db.execute("SELECT count(*) FROM dm_valuations WHERE bond_code='232680045.IB'").fetchone()[0] == 1
        item = db.execute(
            "SELECT status FROM import_plan_items WHERE plan_id=? AND bond_code='232680045.IB'", (plan["plan_id"],)
        ).fetchone()
        assert item[0] == "DONE"


def test_failed_bond_rolls_back_business_rows_and_stays_retryable(golden_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine

    with closing(open_connection(golden_db)) as db:
        plan = _plan(db)
        import_engine.start_plan(db, plan["plan_id"])
        db.execute("DELETE FROM dm_valuations WHERE bond_code='232680045.IB'")
        db.commit()

        # A batch whose first row is valid but whose trade violates the schema: the valuation
        # must be rolled back with it (one bond = one transaction).
        from backend.app.providers.base import NormalizedBatch

        broken = NormalizedBatch(
            dm_valuations=_batch().dm_valuations,
            dm_trades=[{"dedup_hash": "x", "bond_code": "232680045.IB"}],  # NOT NULL columns missing
        )
        with pytest.raises(sqlite3.Error):
            import_engine.commit_bond(db, plan["plan_id"], "232680045.IB", broken)
        # Nothing was written, and the item is still PENDING (not DONE).
        assert db.execute("SELECT count(*) FROM dm_valuations WHERE bond_code='232680045.IB'").fetchone()[0] == 0
        assert db.execute(
            "SELECT status FROM import_plan_items WHERE plan_id=? AND bond_code='232680045.IB'", (plan["plan_id"],)
        ).fetchone()[0] == "PENDING"

        import_engine.mark_bond_failed(db, plan["plan_id"], "232680045.IB", "boom")
        plan_now = import_engine.get_plan(db, plan["plan_id"])
        assert plan_now["failed_bonds"] == 1
        assert import_engine.retry_failed_items(db, plan["plan_id"]) == 1
        assert import_engine.get_plan(db, plan["plan_id"])["items"][0]["status"] == "PENDING"


def test_pause_resume_and_finish_semantics(golden_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine

    with closing(open_connection(golden_db)) as db:
        plan = _plan(db)
        import_engine.start_plan(db, plan["plan_id"])
        paused = import_engine.pause_plan(db, plan["plan_id"], "PAUSED_CAPTCHA")
        assert paused["status"] == "PAUSED_CAPTCHA"
        # A paused plan refuses commits until resumed.
        with pytest.raises(import_engine.PlanStateError):
            import_engine.commit_bond(db, plan["plan_id"], "232680045.IB", _batch())
        assert import_engine.resume_plan(db, plan["plan_id"])["status"] == "RUNNING"
        import_engine.commit_bond(db, plan["plan_id"], "232680045.IB", _batch())
        finished = import_engine.finish_plan(db, plan["plan_id"])
        # 232680045.IB is the only item; it is DONE, so the plan completes and releases the lock.
        assert finished["status"] == "COMPLETED"


def test_finish_with_failures_holds_the_lock(golden_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine

    with closing(open_connection(golden_db)) as db:
        plan = _plan(db, codes=["232680045.IB", "232480007.IB"])
        import_engine.start_plan(db, plan["plan_id"])
        import_engine.commit_bond(db, plan["plan_id"], "232680045.IB", _batch())
        import_engine.mark_bond_failed(db, plan["plan_id"], "232480007.IB", "api down")
        finished = import_engine.finish_plan(db, plan["plan_id"])
        assert finished["status"] == "PAUSED_USER"
        assert finished["failed_bonds"] == 1
        # The single-active index still sees this plan, so a new plan is refused.
        with pytest.raises(import_engine.PlanConflictError):
            _plan(db)


def test_dm_only_approximate_balance_is_superseded_by_exact_wind(golden_db):
    """DM_ONLY writes is_approx=1; a later exact Wind row must replace it for that day."""
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch
    from backend.app.services import import_engine

    with closing(open_connection(golden_db)) as db:
        import_engine.apply_batch(db, NormalizedBatch(historical_outstanding=[{
            "bond_code": "232680045.IB", "trade_date": "2026-06-01", "outstanding_wan": 1000.0,
            "is_approx": 1, "source_label": "DM发行规模近似", "imported_at": "2026-12-14T00:00:00Z",
        }]))
        db.commit()
        import_engine.apply_batch(db, NormalizedBatch(historical_outstanding=[{
            "bond_code": "232680045.IB", "trade_date": "2026-06-01", "outstanding_wan": 1100.0,
            "is_approx": 0, "source_label": "Wind Excel", "imported_at": "2026-12-14T00:00:00Z",
        }]))
        db.commit()
        rows = db.execute(
            "SELECT outstanding_wan, is_approx FROM historical_outstanding "
            "WHERE bond_code='232680045.IB' AND trade_date='2026-06-01'"
        ).fetchall()
        assert [tuple(row) for row in rows] == [(1100.0, 0)]


def test_recover_interrupted_requeues_running_items_in_paused_plan(golden_db):
    """A force quit while a paused plan still had an in-flight RUNNING item must requeue it."""
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine

    with closing(open_connection(golden_db)) as db:
        with db:
            db.execute(
                "INSERT INTO import_plans(plan_id,status,channel_mode,date_start,date_end,total_bonds,completed_bonds,created_at,updated_at) "
                "VALUES('p2','PAUSED_USER','DM_ONLY','2026-01-05','2026-01-05',2,1,'t','t')"
            )
            db.executemany(
                "INSERT INTO import_plan_items(plan_id,bond_code,action_type,status,updated_at) VALUES('p2',?,'FULL',?,'t')",
                [("A.IB", "DONE"), ("B.IB", "RUNNING")],
            )
        import_engine.recover_interrupted(db)
        plan = import_engine.get_plan(db, "p2")
        assert plan["status"] == "PAUSED_USER"
        assert {i["bond_code"]: i["status"] for i in plan["items"]} == {"A.IB": "DONE", "B.IB": "PENDING"}


def test_commit_after_abandon_is_rejected_atomically(golden_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine

    with closing(open_connection(golden_db)) as db:
        plan = _plan(db)
        import_engine.start_plan(db, plan["plan_id"])
        db.execute("UPDATE import_plan_items SET status='RUNNING' WHERE plan_id=?", (plan["plan_id"],))
        db.commit()
        import_engine.abandon_plan(db, plan["plan_id"])
        with pytest.raises(import_engine.PlanStateError):
            import_engine.commit_bond(db, plan["plan_id"], "232680045.IB", _batch())
        assert db.execute("SELECT status FROM import_plans WHERE plan_id=?", (plan["plan_id"],)).fetchone()[0] == "ABANDONED"
