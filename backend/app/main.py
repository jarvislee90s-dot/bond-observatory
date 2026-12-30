from __future__ import annotations

import secrets
from pathlib import Path
from typing import Callable

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.db.bootstrap import bootstrap_cold_start
from backend.app.db.calendar_2027_exchange import migrate_legacy_exchange_2027
from backend.app.db.calendar_2027_ib import migrate_legacy_ib_2027
from backend.app.db.connection import enable_wal, open_connection
from backend.app.paths import resolve_resource_path
from backend.app.routers import dataset, import_routes, observatory, system, workspaces
from backend.app.security import ALLOWED_ORIGIN_PATTERN, LocalSecurityMiddleware
from backend.app.services import balance_units, executor_guard, import_engine
from backend.app.services.observatory_query import get_meta


def _is_bundled_fixture(path: Path) -> bool:
    """True when ``path`` is the read-only bundled golden sample.

    The sample may be opened read-only (tests and package export do), but it
    must never become the application work database: WAL and writes would
    mutate the shipped fixture and its published digest.
    """
    golden = resolve_resource_path("golden_observatory.sqlite")
    try:
        return path.samefile(golden)
    except OSError:
        return path == golden


def _resolve_work_database(db_path: Path | None) -> Path:
    if db_path is None:
        # Cold start copies the bundled fixture into the per-user data
        # directory; it never returns or writes the fixture itself.
        return bootstrap_cold_start()
    path = Path(db_path).expanduser().resolve()
    if _is_bundled_fixture(path):
        raise ValueError(
            f"db_path points at the bundled read-only golden sample ({path}); "
            "pass a writable work database copy instead of the shipped fixture"
        )
    return path


def create_app(db_path: Path | None = None, local_token: str | None = None, on_shutdown: Callable[[], None] | None = None) -> FastAPI:
    from backend.app.services import runtime_guard
    if runtime_guard.offline_source_forbidden():
        raise RuntimeError("OFFLINE_SOURCE_FORBIDDEN_IN_RELEASE: 正式安装包禁止启用测试假源")
    path = _resolve_work_database(db_path)
    # The work database is switched to WAL here, at application start, not in
    # the cold-start copy: the fixture stays byte-identical and the shipped
    # digest remains valid, while the user work database gets WAL semantics.
    # A missing explicit path is left to open_connection, which reports the
    # unsupported schema instead of this function silently creating a file.
    if path.exists():
        enable_wal(path)
    # Only a fresh copy of the frozen bundled sample carries the provenance marker.  Its
    # legacy 亿元 balances are converted once to 万元 before the first business read;
    # historical user databases and foreign packages have no marker and are never
    # auto-converted as a whole.
    balance_units.maybe_convert_frozen_copy(path)
    connection = open_connection(path)
    try:
        import_engine.ensure_import_plan_columns(connection)
        # Meta reads calendar date bounds, not open flags. Keep its potentially
        # large curve queries outside the calendar migration's SQLite write lock.
        meta = get_meta(connection)
        # One transaction for all four markets, including upgrades from v0.1.0.
        with connection:
            migrate_legacy_ib_2027(connection)
            migrate_legacy_exchange_2027(connection)
    finally:
        connection.close()
    app = FastAPI(title="Bond Observatory Local API", version="2.0")
    app.state.db_path = path
    app.state.local_token = local_token or secrets.token_hex(32)
    app.state.on_shutdown = on_shutdown
    app.state.meta_cache = meta
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[],
        allow_origin_regex=ALLOWED_ORIGIN_PATTERN,
        allow_credentials=False,
        # DELETE is required by the credential/session clearing endpoints: without it the
        # browser's preflight is answered 400 and the settings card can never clear.
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Local-Token"],
        max_age=600,
    )
    app.add_middleware(LocalSecurityMiddleware)
    app.include_router(system.router)
    app.include_router(observatory.router)
    app.include_router(dataset.router)
    from backend.app.routers import packages
    app.include_router(packages.router)
    app.include_router(import_routes.router)
    app.include_router(import_routes.settings_router)
    app.include_router(workspaces.router)
    # Phase 2 C: acquire the OS-level per-work-database execution lock *before* startup
    # recovery.  A second live instance on the same DB must not requeue the running
    # instance's in-flight items or claim execution; it reports a conflict instead.  The
    # lock is released automatically on crash/exit, so force-quit recovery still works.
    owns_execution = executor_guard.acquire_execution(path)
    app.state.executor_owner = owns_execution
    if owns_execution:
        # An interrupted run (crash, force quit, kill) leaves a RUNNING plan whose worker no
        # longer exists. Recovery runs once at startup while holding the lock.
        from backend.app.db.connection import open_connection as _open
        with _open(path, verify=False) as startup:
            import_engine.recover_interrupted(startup)
    from backend.app.services.import_runner import ImportRunner
    from backend.app.services.observatory_query import invalidate_basket_cache

    def _on_import_write(_bond_code, _tables, _written):
        app.state.meta_cache = None
        invalidate_basket_cache(path)

    # A non-owner runner refuses dispatch; the owning process runs the background loop.
    runner = ImportRunner(path, enabled=owns_execution, on_write=_on_import_write)
    app.state.import_runner = runner
    previous_shutdown = on_shutdown

    def _shutdown() -> None:
        # Mark exiting first so concurrent mutations observe the handoff (never treating an
        # exiting worker as the active executor), then stop at a bond boundary and wait.
        if owns_execution:
            executor_guard.mark_exiting(path)
        runner.stop()
        runner.wait(timeout=10)
        # Never release the cross-instance execution lock if the worker thread timed out
        # and is still alive: doing so would let a second instance mutate the same plan.
        if owns_execution and not runner.worker_alive():
            executor_guard.clear_exiting(path)
            executor_guard.release_execution(path)
        if previous_shutdown is not None:
            previous_shutdown()

    app.state.on_shutdown = _shutdown
    return app


app = None
