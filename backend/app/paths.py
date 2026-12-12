from __future__ import annotations

import os
import sys
from pathlib import Path


APP_DIRECTORY = "BondObservatory"
DATABASE_FILENAME = "observatory_v2.sqlite"


def get_data_dir() -> Path:
    """Resolve and create the per-user data directory without touching it in tests."""
    override = os.environ.get("BOND_OBS_DATA_DIR")
    if override:
        path = Path(override).expanduser()
    elif sys.platform == "win32":
        path = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP_DIRECTORY
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_DIRECTORY
    else:
        path = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_DIRECTORY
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
