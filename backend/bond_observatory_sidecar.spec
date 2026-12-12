# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller one-file sidecar for the Bond Observatory local API.

Build from the repository root so that ``SPECPATH`` points at ``backend/``:

    python -m PyInstaller --noconfirm --clean \\
        --distpath src-tauri/binaries --workpath .tmp/pyinstaller \\
        backend/bond_observatory_sidecar.spec

The executable is named after the Rust target triple because Tauri resolves
``bundle.externalBin`` entries as ``<name>-<target-triple>[.exe]``. The host
triple is used by default; set ``TAURI_ENV_TARGET_TRIPLE`` when cross-building
so the sidecar matches the target Tauri compiles for.
"""

import os
import subprocess
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
RESOURCES = ROOT / "backend" / "resources"

RESOURCE_FILES = (
    "golden_observatory.sqlite",
    "golden_observatory.sqlite.sha256",
    "golden_manifest.json",
    "fallback_calendar.json",
    "schema.sql",
)
missing = [name for name in RESOURCE_FILES if not (RESOURCES / name).is_file()]
if missing:
    raise SystemExit(f"Missing sidecar resources in {RESOURCES}: {', '.join(missing)}")

triple = os.environ.get("TAURI_ENV_TARGET_TRIPLE", "").strip()
if not triple:
    host = subprocess.check_output(["rustc", "-vV"], text=True)
    triple = next(
        line.split(":", 1)[1].strip()
        for line in host.splitlines()
        if line.startswith("host:")
    )

datas = [(str(RESOURCES / name), "resources") for name in RESOURCE_FILES]

hiddenimports = [
    # uvicorn selects its loop and HTTP protocol implementations dynamically.
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    # Excel import/export and multipart preview/submit endpoints.
    "openpyxl",
    "python_multipart",
    "multipart",
]

a = Analysis(
    [str(ROOT / "backend" / "sidecar_entry.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[str(ROOT / "backend" / "pyinstaller_hooks")],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["playwright", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=f"bond-observatory-sidecar-{triple}",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
)
