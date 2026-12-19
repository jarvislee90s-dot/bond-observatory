from __future__ import annotations

import json
import os
import sys
from pathlib import Path


APP_DIRECTORY = "BondObservatory"
DATABASE_FILENAME = "observatory_v2.sqlite"
STORAGE_POINTER_FILENAME = "storage.json"


def get_default_data_dir() -> Path:
    """Return the OS-standard per-user data directory without creating it."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_DIRECTORY
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_DIRECTORY
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / APP_DIRECTORY


def get_storage_pointer_path() -> Path:
    return get_default_data_dir() / STORAGE_POINTER_FILENAME


def _read_pointer_data_dir(pointer_path: Path) -> Path:
    try:
        payload = json.loads(pointer_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(
            f"无法解析存储目录配置文件 {pointer_path}: {exc}。请修复或删除该文件后重新选择目录。"
        ) from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"存储目录配置文件格式无效: {pointer_path}")
    raw_dir = payload.get("data_dir")
    if not isinstance(raw_dir, str) or not raw_dir.strip():
        raise RuntimeError(f"存储目录配置文件缺少有效的 data_dir 字段: {pointer_path}")
    target = Path(raw_dir.strip()).expanduser()
    if not target.exists() or not target.is_dir():
        raise RuntimeError(
            f"配置的存储目录不存在或不可访问: {target}。请检查磁盘挂载状态或重新选择存储目录。"
        )
    if not os.access(target, os.R_OK | os.W_OK):
        raise RuntimeError(
            f"配置的存储目录没有读写权限: {target}。请检查目录权限或重新选择存储目录。"
        )
    return target


def get_data_dir() -> Path:
    """Resolve and create the per-user data directory without touching it in tests."""
    override = os.environ.get("BOND_OBS_DATA_DIR")
    if override and override.strip():
        path = Path(override.strip()).expanduser()
        path.mkdir(parents=True, exist_ok=True)
        return path
    pointer = get_storage_pointer_path()
    if pointer.exists():
        return _read_pointer_data_dir(pointer)
    path = get_default_data_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_db_path() -> Path:
    return get_data_dir() / DATABASE_FILENAME


def resolve_resource_path(rel_path: str) -> Path:
    if Path(rel_path).is_absolute() or ".." in Path(rel_path).parts:
        raise ValueError("Resource paths must be relative and contained")
    frozen_root = getattr(sys, "_MEIPASS", None)
    root = Path(frozen_root) if frozen_root else Path(__file__).resolve().parents[1]
    return root / "resources" / rel_path
