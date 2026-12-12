from __future__ import annotations

import secrets
from pathlib import Path
from typing import Callable

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.db.bootstrap import bootstrap_cold_start
from backend.app.db.connection import open_connection
from backend.app.routers import dataset, observatory, system
from backend.app.security import ALLOWED_ORIGIN_PATTERN, LocalSecurityMiddleware
from backend.app.services.observatory_query import get_meta


def create_app(db_path: Path | None = None, local_token: str | None = None, on_shutdown: Callable[[], None] | None = None) -> FastAPI:
    path = Path(db_path).expanduser().resolve() if db_path is not None else bootstrap_cold_start()
    connection = open_connection(path)
    connection.execute("PRAGMA journal_mode=WAL")
    meta = get_meta(connection)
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
