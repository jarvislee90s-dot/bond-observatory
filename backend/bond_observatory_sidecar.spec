from pathlib import Path
import subprocess

ROOT = Path(SPECPATH).resolve().parent
host = subprocess.check_output(["rustc", "-vV"], text=True)
triple = next(line.split(":", 1)[1].strip() for line in host.splitlines() if line.startswith("host:"))

a = Analysis(
    [str(ROOT / "backend" / "sidecar_entry.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(ROOT / "backend" / "resources" / name), "resources") for name in (
        "golden_observatory.sqlite", "golden_observatory.sqlite.sha256", "golden_manifest.json",
        "fallback_calendar.json", "schema.sql",
    )],
    hiddenimports=[
        "uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl", "uvicorn.lifespan.on", "openpyxl", "multipart",
    ],
    hookspath=[str(ROOT / "backend" / "pyinstaller_hooks")], hooksconfig={}, runtime_hooks=[], excludes=[], noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name=f"bond-observatory-sidecar-{triple}", debug=False,
          bootloader_ignore_signals=False, strip=False, upx=False, console=True, disable_windowed_traceback=False)
