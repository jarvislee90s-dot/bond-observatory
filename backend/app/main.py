from __future__ import annotations

import secrets
from pathlib import Path
from typing import Callable

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.db.bootstrap import bootstrap_cold_start
from backend.app.db.connection import enable_wal, open_connection
from backend.app.paths import resolve_resource_path
from backend.app.routers import dataset, observatory, system
from backend.app.security import ALLOWED_ORIGIN_PATTERN, LocalSecurityMiddleware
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
    path = _resolve_work_database(db_path)
    # The work database is switched to WAL here, at application start, not in
    # the cold-start copy: the fixture stays byte-identical and the shipped
    # digest remains valid, while the user work database gets WAL semantics.
    # A missing explicit path is left to open_connection, which reports the
    # unsupported schema instead of this function silently creating a file.
    if path.exists():
        enable_wal(path)
    connection = open_connection(path)
    try:
        meta = get_meta(connection)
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
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-Local-Token"],
        max_age=600,
    )
    app.add_middleware(LocalSecurityMiddleware)
    app.include_router(system.router)
    app.include_router(observatory.router)
    app.include_router(dataset.router)
    from backend.app.routers import packages
    app.include_router(packages.router)
    return app


app = None
