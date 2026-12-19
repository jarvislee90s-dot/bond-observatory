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
import sys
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
SKILLS_DIR = RESOURCES / "skills"
if SKILLS_DIR.is_dir():
    datas.append((str(SKILLS_DIR), "resources/skills"))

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
    # AES-GCM credential store (backend/app/providers/dm_credentials.py).
    "cryptography",
    "cryptography.hazmat.primitives.ciphers.aead",
    "cryptography.hazmat.primitives.ciphers",
    "cryptography.hazmat.backends",
    # Provider modules are imported lazily from the route module.
    "backend.app.providers.dm_provider",
    "backend.app.providers.dm_cdp",
    "backend.app.providers.dm_credentials",
    "backend.app.providers.wind_provider",
    "backend.app.providers.wind_base",
    "backend.app.services.import_runner",
    "backend.app.services.import_engine",
    "backend.app.services.selection_token",
    "backend.app.services.balance_units",
    "backend.app.services.executor_guard",
    "backend.app.providers.gap_planner",
    "backend.app.providers.chinabond_provider",
    "backend.app.services.wind_template_importer",
    "backend.app.services.curve_sync",
    "backend.app.providers.issuer_pool",
    "backend.app.services.issuer_context",
    "backend.app.services.issuer_snapshot",
    "backend.app.services.runtime_guard",
    "backend.app.mcp_server",
    "backend.app.services.agent_tools",
    "backend.app.services.workspace_store",
    "backend.app.routers.workspaces",
]
if os.name == "nt":
    # Only the Windows COM driver needs these; they are absent on macOS by design.
    hiddenimports += [
        "pythoncom",
        "pywintypes",
        "win32com",
        "win32com.client",
        "backend.app.providers.wind_win",
        "backend.app.providers.wind_batches",
    ]
elif sys.platform == "darwin":
    hiddenimports += ["backend.app.providers.wind_mac"]
else:
    hiddenimports += ["backend.app.providers.wind_mac"]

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
