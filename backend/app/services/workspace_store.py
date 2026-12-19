from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


WORKSPACES_FILENAME = "saved_workspaces.json"
MAX_IMPORT_BYTES = 2 * 1024 * 1024
EXPORT_FORMAT = "bond_observatory_workspace"
ALLOWED_SECTIONS = {"config", "market", "chips"}
STORE_VERSION = 1

_LOCK = threading.RLock()


class WorkspaceStoreError(ValueError):
    """Raised when workspace payload or storage file is invalid."""


class WorkspaceCorruptError(WorkspaceStoreError):
    """Raised when saved_workspaces.json is corrupt or unreadable."""


class WorkspaceNotFoundError(LookupError):
    """Raised when a workspace ID does not exist."""


class _ConfigSnapshot(BaseModel):
    model_config = ConfigDict(extra="allow")

    ids: list[Any]
    hidden: list[Any]
    start: str | None = None
    end: str | None = None


class _WorkspaceSummary(BaseModel):
    model_config = ConfigDict(extra="allow")

    bondCount: int = 0
    curveCount: int = 0
    bondCodesPreview: list[str] = Field(default_factory=list)
    dateRange: dict[str, Any] | str | None = None
    chipGroupCount: int = 0
    legendGroupCount: int = 0


class _WorkspacePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    note: str = ""
    sections: list[str]
    landingRoute: str
    summary: dict[str, Any] = Field(default_factory=dict)
    snapshot: dict[str, Any]
    pinned: bool = False

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped or len(stripped) > 80:
            raise ValueError("方案名称长度必须在 1 到 80 个字符之间")
        return stripped

    @field_validator("note")
    @classmethod
    def _validate_note(cls, value: str) -> str:
        if len(value) > 1000:
            raise ValueError("方案备注长度不能超过 1000 个字符")
        return value

    @field_validator("sections")
    @classmethod
    def _validate_sections(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("sections 不能为空")
        deduped: list[str] = []
        seen: set[str] = set()
        for item in value:
            if not isinstance(item, str) or item not in ALLOWED_SECTIONS:
                raise ValueError(f"非法 section: {item!r}")
            if item not in seen:
                seen.add(item)
                deduped.append(item)
        if "config" not in seen:
            raise ValueError("sections 必须包含 'config'")
        return deduped

    @field_validator("landingRoute")
    @classmethod
    def _validate_landing_route(cls, value: str) -> str:
        if value not in ALLOWED_SECTIONS:
            raise ValueError(f"非法 landingRoute: {value!r}")
        return value

    @field_validator("summary")
    @classmethod
    def _validate_summary(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _WorkspaceSummary.model_validate(value).model_dump()

    @field_validator("snapshot")
    @classmethod
    def _validate_snapshot(cls, value: dict[str, Any]) -> dict[str, Any]:
        cfg = value.get("config")
        if not isinstance(cfg, dict):
            raise ValueError("snapshot.config 必须是对象")
        validated_cfg = _ConfigSnapshot.model_validate(cfg).model_dump()
        merged = dict(value)
        merged["config"] = validated_cfg
        return merged


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _store_path(data_dir: Path) -> Path:
    return Path(data_dir) / WORKSPACES_FILENAME


def _validate_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise WorkspaceStoreError("方案数据必须是 JSON 对象")
    try:
        return _WorkspacePayload.model_validate(payload).model_dump()
    except ValidationError as exc:
        raise WorkspaceStoreError(str(exc)) from exc


def _read_items(data_dir: Path) -> list[dict[str, Any]]:
    path = _store_path(data_dir)
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise WorkspaceCorruptError(f"自选方案文件损坏，无法解析 JSON: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("version") != STORE_VERSION or not isinstance(raw.get("items"), list):
        raise WorkspaceCorruptError("自选方案文件格式无效：需要 version=1 且 items 为数组")
    return raw["items"]


def _write_items_atomic(data_dir: Path, items: list[dict[str, Any]]) -> None:
    target_dir = Path(data_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = _store_path(target_dir)
    content = json.dumps({"version": STORE_VERSION, "items": items}, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(prefix=".saved_workspaces_", suffix=".tmp", dir=str(target_dir))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _sort_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pinned = [item for item in items if bool(item.get("pinned"))]
    unpinned = [item for item in items if not bool(item.get("pinned"))]
    pinned.sort(key=lambda item: str(item.get("updatedAt") or ""), reverse=True)
    unpinned.sort(key=lambda item: str(item.get("updatedAt") or ""), reverse=True)
    return pinned + unpinned


def list_workspaces(data_dir: Path) -> list[dict[str, Any]]:
    with _LOCK:
        return _sort_items(_read_items(data_dir))


def create_workspace(data_dir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    validated = _validate_payload(payload)
    now = _now_iso()
    record: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "name": validated["name"],
        "note": validated["note"],
        "pinned": validated["pinned"],
        "sections": validated["sections"],
        "landingRoute": validated["landingRoute"],
        "summary": validated["summary"],
        "snapshot": validated["snapshot"],
        "createdAt": now,
        "updatedAt": now,
    }
    with _LOCK:
        items = _read_items(data_dir)
        items.append(record)
        _write_items_atomic(data_dir, items)
    return record


def update_workspace(data_dir: Path, workspace_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(patch, dict):
        raise WorkspaceStoreError("更新内容必须是 JSON 对象")
    with _LOCK:
        items = _read_items(data_dir)
        for idx, existing in enumerate(items):
            if existing.get("id") == workspace_id:
                merged = dict(existing)
                for key in ("name", "note", "pinned", "sections", "landingRoute", "summary", "snapshot"):
                    if key in patch:
                        merged[key] = patch[key]
                validated = _validate_payload(merged)
                updated: dict[str, Any] = {
                    "id": existing["id"],
                    "name": validated["name"],
                    "note": validated["note"],
                    "pinned": validated["pinned"],
                    "sections": validated["sections"],
                    "landingRoute": validated["landingRoute"],
                    "summary": validated["summary"],
                    "snapshot": validated["snapshot"],
                    "createdAt": existing.get("createdAt") or _now_iso(),
                    "updatedAt": _now_iso(),
                }
                items[idx] = updated
                _write_items_atomic(data_dir, items)
                return updated
    raise WorkspaceNotFoundError(f"未找到自选方案: {workspace_id}")


def delete_workspace(data_dir: Path, workspace_id: str) -> None:
    with _LOCK:
        items = _read_items(data_dir)
        remaining = [item for item in items if item.get("id") != workspace_id]
        if len(remaining) == len(items):
            raise WorkspaceNotFoundError(f"未找到自选方案: {workspace_id}")
        _write_items_atomic(data_dir, remaining)


def import_workspace_json(data_dir: Path, raw_bytes: bytes) -> dict[str, Any]:
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise WorkspaceStoreError(f"导入文件超过大小上限 ({MAX_IMPORT_BYTES} bytes)")
    try:
        envelope = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise WorkspaceStoreError(f"无法解析导入 JSON 文件: {exc}") from exc
    if not isinstance(envelope, dict):
        raise WorkspaceStoreError("导入文件顶层必须是 JSON 对象")
    if envelope.get("format") != EXPORT_FORMAT:
        raise WorkspaceStoreError(f"不支持的导入格式: {envelope.get('format')!r}")
    if envelope.get("version") != STORE_VERSION:
        raise WorkspaceStoreError(f"不支持的导入版本: {envelope.get('version')!r}")
    workspace = envelope.get("workspace")
    if not isinstance(workspace, dict):
        raise WorkspaceStoreError("导入文件缺少有效的 workspace 对象")
    sanitized = dict(workspace)
    sanitized.pop("id", None)
    sanitized.pop("createdAt", None)
    sanitized.pop("updatedAt", None)
    sanitized["pinned"] = False
    return create_workspace(data_dir, sanitized)
