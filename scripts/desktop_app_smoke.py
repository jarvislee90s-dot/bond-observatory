from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

import httpx


ROOT = Path(__file__).resolve().parents[1]


def process_ids(prefix: str) -> set[int]:
    rows = subprocess.check_output(["ps", "-axo", "pid=,comm="], text=True).splitlines()
    result = set()
    for row in rows:
        parts = row.strip().split(None, 1)
        if len(parts) == 2 and parts[1].startswith(prefix):
            result.add(int(parts[0]))
    return result


def listening_port(children: set[int]) -> int | None:
    if not children:
        return None
    result = subprocess.run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-a", "-p", ",".join(map(str, children))],
                            capture_output=True, text=True)
    match = re.search(r"127\.0\.0\.1:(\d+) \(LISTEN\)", result.stdout)
    return int(match.group(1)) if match else None


def run(app: Path, count: int, screenshot: Path | None = None) -> dict:
    if platform.system() != "Darwin":
        raise RuntimeError("Packaged .app smoke testing currently requires macOS")
    executable = app / "Contents" / "MacOS" / "bond-observatory"
    prefix = str(app / "Contents" / "MacOS" / "bond-observatory-sidecar")
    initial = process_ids(prefix)
    if initial:
        raise RuntimeError(f"Stale processes from this app must be cleaned before testing: {sorted(initial)}")
    data = ROOT / ".tmp" / "desktop-app-acceptance"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir(parents=True, exist_ok=True)
    log_path = ROOT / ".tmp" / "desktop-app-acceptance.log"
    environment = os.environ.copy()
    environment["BOND_OBS_DATA_DIR"] = str(data)
    if screenshot:
        screenshot.parent.mkdir(parents=True, exist_ok=True)
        screenshot.unlink(missing_ok=True)
    runs = []
    with log_path.open("w") as log:
        for index in range(count):
            started = time.monotonic()
            run_environment = environment.copy()
            if index == 0 and screenshot:
                run_environment["BOND_OBS_SELF_SCREENSHOT"] = str(screenshot)
            process = subprocess.Popen([str(executable)], env=run_environment, stdout=log, stderr=subprocess.STDOUT)
            new_children: set[int] = set()
            port = None
            try:
                while time.monotonic() - started < 10:
                    if process.poll() is not None:
                        raise RuntimeError(f"Desktop app exited early with {process.returncode}; see {log_path}")
                    new_children = process_ids(prefix)
                    port = listening_port(new_children)
                    if port:
                        break
                    time.sleep(0.1)
                if not new_children or not port:
                    raise RuntimeError("Packaged sidecar did not expose a dynamic loopback port within 10 seconds")
                response = httpx.get(f"http://127.0.0.1:{port}/api/health", trust_env=False, timeout=2)
                if response.status_code != 200 or response.json()["bond_count"] != 24:
                    raise RuntimeError(f"Packaged dynamic-port health failed: {response.status_code} {response.text}")
                time.sleep(0.5)  # allow Tauri to reveal the window after its own health handshake
                new_children = process_ids(prefix)
                if index == 0 and screenshot:
                    deadline_capture = time.monotonic() + 20
                    while not screenshot.exists() and time.monotonic() < deadline_capture:
                        time.sleep(0.1)
                    if not screenshot.exists():
                        raise RuntimeError(f"Self webview snapshot was not created; see {log_path}")
                    subprocess.run(["sips", "-Z", "1600", str(screenshot)], capture_output=True, check=True)
                    print(f"SELF_CAPTURE_OK={{\"path\":\"{screenshot}\",\"bytes\":{screenshot.stat().st_size}}}", flush=True)
                quit_result = None
                for _ in range(3):
                    quit_result = subprocess.run(
                        ["osascript", "-e", 'tell application id "com.bondobservatory.desktop" to quit'],
                        capture_output=True, text=True, timeout=10,
                    )
                    if quit_result.returncode == 0:
                        break
                    time.sleep(0.5)
                if quit_result.returncode:
                    raise RuntimeError(quit_result.stderr.strip() or "Desktop quit Apple event failed")
                process.wait(timeout=10)
                if process.returncode != 0:
                    raise RuntimeError(f"Desktop app returned {process.returncode}")
                deadline = time.monotonic() + 2
                while process_ids(prefix) and time.monotonic() < deadline:
                    time.sleep(0.05)
                remaining = process_ids(prefix)
                if remaining:
                    raise RuntimeError(f"Residual sidecar processes after desktop quit: {sorted(remaining)}")
                with sqlite3.connect(data / "observatory_v2.sqlite") as connection:
                    if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise RuntimeError("Desktop database failed quick_check")
                    bonds = connection.execute("SELECT count(*) FROM bonds").fetchone()[0]
                runs.append({"restart": index + 1, "exit_code": process.returncode, "dynamic_port": port,
                             "health_status": response.json()["status"], "remaining_sidecars": 0,
                             "bond_count": bonds, "seconds": round(time.monotonic() - started, 3)})
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=3)
                for pid in process_ids(prefix):
                    subprocess.run(["kill", "-9", str(pid)], capture_output=True)
    return {"status": "PASS", "app": str(app), "screenshot": str(screenshot) if screenshot else None, "runs": runs}


def main() -> int:
    parser = argparse.ArgumentParser(description="Real packaged desktop launch/quit smoke test")
    parser.add_argument("--app", type=Path, default=ROOT / "src-tauri" / "target" / "release" / "bundle" / "macos" / "Bond Observatory.app")
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.app.resolve(), args.count, args.screenshot.resolve() if args.screenshot else None), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
