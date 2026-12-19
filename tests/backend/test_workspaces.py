from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from backend.app.services import workspace_store
from backend.app.services.workspace_store import (
    EXPORT_FORMAT,
    MAX_IMPORT_BYTES,
    WORKSPACES_FILENAME,
    WorkspaceNotFoundError,
    WorkspaceStoreError,
    create_workspace,
    delete_workspace,
    import_workspace_json,
    list_workspaces,
    update_workspace,
)


def _valid_payload(**overrides) -> dict:
    base = {
        "name": "城投观察组合",
        "note": "重点跟踪 2025 年估值利差",
        "sections": ["config", "market", "chips"],
        "landingRoute": "market",
        "summary": {
            "bondCount": 2,
            "curveCount": 1,
            "bondCodesPreview": ["102480001.IB", "102480002.IB"],
            "dateRange": {"start": "2024-01-01", "end": "2024-12-31"},
            "chipGroupCount": 2,
            "legendGroupCount": 1,
        },
        "snapshot": {
            "config": {
                "ids": ["102480001.IB", "102480002.IB"],
                "hidden": [],
                "start": "2024-01-01",
                "end": "2024-12-31",
            },
            "market": {"curves": ["CDB"]},
            "chips": {"groups": []},
        },
    }
    base.update(overrides)
    return base


class TestWorkspaceStore:
    def test_list_empty_dir(self, tmp_path: Path):
        assert list_workspaces(tmp_path) == []
        assert not (tmp_path / WORKSPACES_FILENAME).exists()

    def test_crud_and_persistence(self, tmp_path: Path):
        created = create_workspace(tmp_path, _valid_payload(name="  初始方案  "))
        assert created["name"] == "初始方案"
        assert created["pinned"] is False
        assert created["createdAt"].endswith("Z")
        assert created["updatedAt"].endswith("Z")
        assert created["id"]

        items = list_workspaces(tmp_path)
        assert len(items) == 1
        assert items[0]["id"] == created["id"]

        # Verify file wrapper structure
        raw = json.loads((tmp_path / WORKSPACES_FILENAME).read_text(encoding="utf-8"))
        assert raw["version"] == 1
        assert isinstance(raw["items"], list)
        assert len(raw["items"]) == 1

        # Partial update
        old_updated = created["updatedAt"]
        time.sleep(0.01)
        updated = update_workspace(
            tmp_path,
            created["id"],
            {"name": "重命名方案", "note": "补充说明", "pinned": True},
        )
        assert updated["name"] == "重命名方案"
        assert updated["note"] == "补充说明"
        assert updated["pinned"] is True
        assert updated["updatedAt"] >= old_updated
        assert updated["createdAt"] == created["createdAt"]

        # Delete
        delete_workspace(tmp_path, created["id"])
        assert list_workspaces(tmp_path) == []

    def test_pinned_sort_order(self, tmp_path: Path):
        w1 = create_workspace(tmp_path, _valid_payload(name="W1"))
        time.sleep(0.01)
        w2 = create_workspace(tmp_path, _valid_payload(name="W2", pinned=True))
        time.sleep(0.01)
        w3 = create_workspace(tmp_path, _valid_payload(name="W3"))
        time.sleep(0.01)
        w4 = create_workspace(tmp_path, _valid_payload(name="W4", pinned=True))

        ordered = [item["id"] for item in list_workspaces(tmp_path)]
        # Pinned first (most recently updated first), then unpinned (most recently updated first)
        assert ordered == [w4["id"], w2["id"], w3["id"], w1["id"]]

    def test_sections_deduplicated_preserving_order(self, tmp_path: Path):
        created = create_workspace(
            tmp_path,
            _valid_payload(sections=["market", "config", "market", "chips", "config"]),
        )
        assert created["sections"] == ["market", "config", "chips"]

    def test_update_and_delete_missing_raise_not_found(self, tmp_path: Path):
        with pytest.raises(WorkspaceNotFoundError):
            update_workspace(tmp_path, "non-existent", {"name": "x"})
        with pytest.raises(WorkspaceNotFoundError):
            delete_workspace(tmp_path, "non-existent")

    def test_corrupt_json_raises_and_does_not_overwrite(self, tmp_path: Path):
        target = tmp_path / WORKSPACES_FILENAME
        corrupt = "{broken json"
        target.write_text(corrupt, encoding="utf-8")

        with pytest.raises(WorkspaceStoreError):
            list_workspaces(tmp_path)
        assert target.read_text(encoding="utf-8") == corrupt

        with pytest.raises(WorkspaceStoreError):
            create_workspace(tmp_path, _valid_payload())
        assert target.read_text(encoding="utf-8") == corrupt

    def test_invalid_envelope_structure_raises(self, tmp_path: Path):
        target = tmp_path / WORKSPACES_FILENAME
        bad = json.dumps({"version": 2, "items": []})
        target.write_text(bad, encoding="utf-8")

        with pytest.raises(WorkspaceStoreError):
            list_workspaces(tmp_path)
        assert target.read_text(encoding="utf-8") == bad

    @pytest.mark.parametrize(
        "patch",
        [
            {"name": "   "},
            {"name": "a" * 81},
            {"note": "n" * 1001},
            {"sections": []},
            {"sections": ["market"]},  # missing config
            {"sections": ["config", "unknown"]},
            {"landingRoute": "invalid"},
            {"snapshot": {}},  # missing config
            {"snapshot": {"config": {"ids": "not-a-list", "hidden": [], "start": None, "end": None}}},
            {"snapshot": {"config": {"ids": [], "hidden": [], "start": 123, "end": None}}},
            {"pinned": "not-a-bool"},
            {"pinned": ["bad"]},
        ],
    )
    def test_validation_rejects_bad_payload(self, tmp_path: Path, patch: dict):
        with pytest.raises(WorkspaceStoreError):
            create_workspace(tmp_path, _valid_payload(**patch))

    def test_import_workspace_json_valid_and_strips_identity(self, tmp_path: Path):
        ws = _valid_payload(name="导入方案", pinned=True)
        ws["id"] = "foreign-id-should-be-ignored"
        ws["createdAt"] = "2000-01-01T00:00:00Z"
        ws["updatedAt"] = "2000-01-01T00:00:00Z"
        envelope = {"format": EXPORT_FORMAT, "version": 1, "workspace": ws}
        raw = json.dumps(envelope, ensure_ascii=False).encode("utf-8")

        imported = import_workspace_json(tmp_path, raw)
        assert imported["id"] != "foreign-id-should-be-ignored"
        assert imported["createdAt"] != "2000-01-01T00:00:00Z"
        assert imported["updatedAt"] != "2000-01-01T00:00:00Z"
        assert imported["pinned"] is False
        assert imported["name"] == "导入方案"

    def test_import_workspace_json_invalid_cases(self, tmp_path: Path):
        # Oversized
        with pytest.raises(WorkspaceStoreError):
            import_workspace_json(tmp_path, b" " * (MAX_IMPORT_BYTES + 1))

        # Bad JSON
        with pytest.raises(WorkspaceStoreError):
            import_workspace_json(tmp_path, b"{not-json")

        # Bad format
        bad_fmt = json.dumps({"format": "other", "version": 1, "workspace": _valid_payload()}).encode()
        with pytest.raises(WorkspaceStoreError):
            import_workspace_json(tmp_path, bad_fmt)

        # Bad version
        bad_ver = json.dumps({"format": EXPORT_FORMAT, "version": 2, "workspace": _valid_payload()}).encode()
        with pytest.raises(WorkspaceStoreError):
            import_workspace_json(tmp_path, bad_ver)

        # Missing workspace dict
        bad_ws = json.dumps({"format": EXPORT_FORMAT, "version": 1, "workspace": []}).encode()
        with pytest.raises(WorkspaceStoreError):
            import_workspace_json(tmp_path, bad_ws)

        # Empty name inside workspace
        empty_name = json.dumps(
            {"format": EXPORT_FORMAT, "version": 1, "workspace": _valid_payload(name="")}
        ).encode()
        with pytest.raises(WorkspaceStoreError):
            import_workspace_json(tmp_path, empty_name)

        # Note too long inside workspace
        long_note = json.dumps(
            {"format": EXPORT_FORMAT, "version": 1, "workspace": _valid_payload(note="x" * 1001)}
        ).encode()
        with pytest.raises(WorkspaceStoreError):
            import_workspace_json(tmp_path, long_note)


class TestWorkspacesAPI:
    def test_crud_and_import_routes(self, client, auth):
        # Initially empty
        resp = client.get("/api/workspaces", headers=auth)
        assert resp.status_code == 200
        assert resp.json() == {"items": []}

        # Create
        resp = client.post("/api/workspaces", json=_valid_payload(), headers=auth)
        assert resp.status_code == 200
        created = resp.json()
        ws_id = created["id"]
        assert created["name"] == "城投观察组合"

        # List
        resp = client.get("/api/workspaces", headers=auth)
        assert resp.status_code == 200
        assert len(resp.json()["items"]) == 1

        # Update
        resp = client.put(
            f"/api/workspaces/{ws_id}",
            json={"name": "更新后的组合", "pinned": True},
            headers=auth,
        )
        assert resp.status_code == 200
        assert resp.json()["name"] == "更新后的组合"
        assert resp.json()["pinned"] is True

        # Update missing -> 404
        resp = client.put(
            "/api/workspaces/does-not-exist",
            json={"name": "x"},
            headers=auth,
        )
        assert resp.status_code == 404

        # Import valid
        envelope = {
            "format": EXPORT_FORMAT,
            "version": 1,
            "workspace": _valid_payload(name="文件导入方案", pinned=True),
        }
        resp = client.post(
            "/api/workspaces/import",
            files={"file": ("ws.json", json.dumps(envelope).encode("utf-8"), "application/json")},
            headers=auth,
        )
        assert resp.status_code == 200
        assert resp.json()["name"] == "文件导入方案"
        assert resp.json()["pinned"] is False

        # Import invalid -> 400
        resp = client.post(
            "/api/workspaces/import",
            files={"file": ("bad.json", b'{"format":"bad"}', "application/json")},
            headers=auth,
        )
        assert resp.status_code == 400

        # Import oversized -> 413
        resp = client.post(
            "/api/workspaces/import",
            files={"file": ("huge.json", b"a" * (MAX_IMPORT_BYTES + 1), "application/json")},
            headers=auth,
        )
        assert resp.status_code == 413

        # Delete
        resp = client.delete(f"/api/workspaces/{ws_id}", headers=auth)
        assert resp.status_code == 200
        assert resp.json() == {"deleted": True, "id": ws_id}

        # Delete missing -> 404
        resp = client.delete(f"/api/workspaces/{ws_id}", headers=auth)
        assert resp.status_code == 404

    def test_cors_preflight_allows_put(self, client):
        resp = client.options(
            "/api/workspaces/some-id",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "PUT",
                "Access-Control-Request-Headers": "Content-Type,X-Local-Token",
            },
        )
        assert resp.status_code == 200
        allow_methods = resp.headers.get("access-control-allow-methods", "")
        assert "PUT" in allow_methods

    def test_corrupt_store_file_returns_500_on_all_routes(self, client, auth):
        data_dir = Path(client.app.state.db_path).parent
        target = data_dir / WORKSPACES_FILENAME
        target.write_text("{broken json", encoding="utf-8")

        assert client.get("/api/workspaces", headers=auth).status_code == 500
        assert client.post("/api/workspaces", json=_valid_payload(), headers=auth).status_code == 500
        assert client.put("/api/workspaces/some-id", json={"name": "x"}, headers=auth).status_code == 500
        assert client.delete("/api/workspaces/some-id", headers=auth).status_code == 500

        envelope = {
            "format": EXPORT_FORMAT,
            "version": 1,
            "workspace": _valid_payload(name="导入测试"),
        }
        import_resp = client.post(
            "/api/workspaces/import",
            files={"file": ("ws.json", json.dumps(envelope).encode("utf-8"), "application/json")},
            headers=auth,
        )
        assert import_resp.status_code == 500
        assert target.read_text(encoding="utf-8") == "{broken json"

    def test_invalid_pinned_type_returns_400(self, client, auth):
        resp = client.post("/api/workspaces", json=_valid_payload(pinned="not-a-bool"), headers=auth)
        assert resp.status_code == 400

        ok = client.post("/api/workspaces", json=_valid_payload(), headers=auth)
        assert ok.status_code == 200
        ws_id = ok.json()["id"]

        bad_put = client.put(f"/api/workspaces/{ws_id}", json={"pinned": ["bad"]}, headers=auth)
        assert bad_put.status_code == 400
