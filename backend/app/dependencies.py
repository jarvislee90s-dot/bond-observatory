from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlite3 import Connection

from backend.app.db.connection import open_connection


def database(request: Request) -> Iterator[Connection]:
    """Per-request connection; startup already performed the expensive integrity check."""
    connection = open_connection(request.app.state.db_path, verify=False)
    try:
        yield connection
    finally:
        connection.close()
