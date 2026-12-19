from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app


ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "backend" / "resources" / "golden_observatory.sqlite"
TOKEN = "phase1-test-token"


@pytest.fixture
def golden_db(tmp_path):
    target = tmp_path / "observatory.sqlite"
    shutil.copy2(GOLDEN, target)
    return target


@pytest.fixture
def app(golden_db):
    return create_app(db_path=golden_db, local_token=TOKEN)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def auth():
    return {"X-Local-Token": TOKEN, "Origin": "http://localhost:5173"}
