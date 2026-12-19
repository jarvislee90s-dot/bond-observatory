from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import paths
from backend.app.db.connection import init_database
from backend.app.main import create_app


TOKEN = "test-storage-token"
HEADERS = {"X-Local-Token": TOKEN}


def test_paths_priority_env_overrides_storage_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    default_root = tmp_path / "default_appdata"
    pointer_target = tmp_path / "pointer_target"
    pointer_target.mkdir()
    env_target = tmp_path / "env_target"

    monkeypatch.setattr(paths, "get_default_data_dir", lambda: default_root / paths.APP_DIRECTORY)
    pointer_path = paths.get_storage_pointer_path()
    pointer_path.parent.mkdir(parents=True, exist_ok=True)
    pointer_path.write_text(json.dumps({"version": 1, "data_dir": str(pointer_target)}), encoding="utf-8")

    monkeypatch.setenv("BOND_OBS_DATA_DIR", str(env_target))
    assert paths.get_data_dir() == env_target
    assert env_target.is_dir()


def test_paths_reads_storage_json_when_env_unset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    default_root = tmp_path / "default_appdata"
    custom_dir = tmp_path / "custom_data"
    custom_dir.mkdir()

    monkeypatch.delenv("BOND_OBS_DATA_DIR", raising=False)
    monkeypatch.setattr(paths, "get_default_data_dir", lambda: default_root / paths.APP_DIRECTORY)
    pointer_path = paths.get_storage_pointer_path()
    pointer_path.parent.mkdir(parents=True, exist_ok=True)
    pointer_path.write_text(json.dumps({"version": 1, "data_dir": str(custom_dir)}), encoding="utf-8")

    assert paths.get_data_dir() == custom_dir


def test_paths_falls_back_to_default_when_no_env_or_pointer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    default_dir = tmp_path / "default_appdata" / paths.APP_DIRECTORY
    monkeypatch.delenv("BOND_OBS_DATA_DIR", raising=False)
    monkeypatch.setattr(paths, "get_default_data_dir", lambda: default_dir)

    resolved = paths.get_data_dir()
    assert resolved == default_dir
    assert resolved.is_dir()


def test_paths_raises_on_corrupt_or_missing_storage_json_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    default_dir = tmp_path / "default_appdata" / paths.APP_DIRECTORY
    default_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.delenv("BOND_OBS_DATA_DIR", raising=False)
    monkeypatch.setattr(paths, "get_default_data_dir", lambda: default_dir)

    pointer_path = paths.get_storage_pointer_path()
    pointer_path.write_text("{not-valid-json", encoding="utf-8")
    with pytest.raises(RuntimeError, match="无法解析存储目录配置文件"):
        paths.get_data_dir()

    missing_dir = tmp_path / "missing_drive_dir"
    pointer_path.write_text(json.dumps({"version": 1, "data_dir": str(missing_dir)}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="配置的存储目录不存在或不可访问"):
        paths.get_data_dir()


def _init_temp_db(data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / paths.DATABASE_FILENAME
    init_database(db_path)
    return db_path


def test_settings_status_reports_data_dir_and_profile_bytes(tmp_path: Path) -> None:
    data_dir = tmp_path / "obs_data"
    db_path = _init_temp_db(data_dir)
    app = create_app(db_path=db_path, local_token=TOKEN)

    with TestClient(app) as client:
        res = client.get("/api/settings/status", headers=HEADERS)
        assert res.status_code == 200
        payload = res.json()
        assert payload["dataDir"] == str(data_dir)
        assert payload["profileBytes"] == 0

        profile_dir = data_dir / "dm-chrome-profile" / "Default"
        profile_dir.mkdir(parents=True, exist_ok=True)
        (profile_dir / "CacheFile").write_bytes(b"a" * 1234)
        (data_dir / "dm-chrome-profile" / "Local State").write_bytes(b"b" * 56)

        res2 = client.get("/api/settings/status", headers=HEADERS)
        assert res2.status_code == 200
        assert res2.json()["profileBytes"] == 1290


def test_clear_browser_cache_only_removes_profile_and_preserves_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "obs_data"
    db_path = _init_temp_db(data_dir)

    profile_dir = data_dir / "dm-chrome-profile" / "Cache"
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "data_0").write_bytes(b"x" * 2048)

    # Sensitive files that must never be touched
    protected = {
        "dm.key": b"secret-key",
        "dm_credentials.enc": b"secret-creds",
        "dm_session.enc": b"secret-session",
    }
    for name, content in protected.items():
        (data_dir / name).write_bytes(content)

    app = create_app(db_path=db_path, local_token=TOKEN)
    with TestClient(app) as client:
        res = client.post("/api/settings/storage/clear-browser-cache", headers=HEADERS)
        assert res.status_code == 200
        assert res.json()["cleared_bytes"] == 2048

        assert (data_dir / "dm-chrome-profile").is_dir()
        assert list((data_dir / "dm-chrome-profile").iterdir()) == []
        assert db_path.exists()
        for name, content in protected.items():
            assert (data_dir / name).read_bytes() == content

        # Blocked when manual auth browser window is active
        from backend.app.routers import import_routes

        monkeypatch.setattr(import_routes, "is_auth_browser_active", lambda: True)
        blocked = client.post("/api/settings/storage/clear-browser-cache", headers=HEADERS)
        assert blocked.status_code == 409
