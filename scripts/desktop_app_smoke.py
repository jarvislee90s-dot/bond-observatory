from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import signal
import sqlite3
import subprocess
import time
from pathlib import Path

import httpx


ROOT = Path(__file__).resolve().parents[1]

# JXA uses the ObjC bridge shipped with macOS, so only the exact Popen process is asked to quit.
# NSRunningApplication is addressed by pid and additionally checked by bundle path, so another
# instance of the same app (same bundle identifier) can never receive this quit request.
TERMINATE_SCRIPT = r"""
ObjC.import('AppKit');
function run(argv) {
  var pid = Number(argv[0]);
  var expected = [argv[1], argv[2]];
  var target = $.NSRunningApplication.runningApplicationWithProcessIdentifier(pid);
  if (target.isNil()) return 'missing';
  var bundle = target.bundleURL;
  if (bundle.isNil()) return 'not-an-app';
  var path = ObjC.unwrap(bundle.path);
  if (expected.indexOf(path) < 0) return 'mismatch:' + path;
  // JXA exposes this zero-argument ObjC method as a property: reading it sends the quit request
  // to this pid only and yields the boolean result.
  var requested = target.terminate;
  return requested ? 'requested' : 'refused';
}
"""


def ps_table() -> dict[int, tuple[int, int, str]]:
    rows = subprocess.check_output(["ps", "-axo", "pid=,ppid=,pgid=,comm="], text=True).splitlines()
    table: dict[int, tuple[int, int, str]] = {}
    for row in rows:
        parts = row.strip().split(None, 3)
        if len(parts) == 4:
            pid, ppid, pgid = (int(value) for value in parts[:3])
            table[pid] = (ppid, pgid, parts[3])
    return table


def descendants(root_pid: int, table: dict[int, tuple[int, int, str]]) -> list[int]:
    children: dict[int, list[int]] = {}
    for pid, (ppid, _pgid, _comm) in table.items():
        children.setdefault(ppid, []).append(pid)
    found: list[int] = []
    stack = [root_pid]
    while stack:
        for child in children.get(stack.pop(), []):
            if child not in found:
                found.append(child)
                stack.append(child)
    return found


def sidecar_pids(app_pid: int, prefix: str) -> list[int]:
    table = ps_table()
    return [pid for pid in descendants(app_pid, table) if table[pid][2].startswith(prefix)]


def listening_port(pids: list[int]) -> int | None:
    if not pids:
        return None
    result = subprocess.run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-a", "-p", ",".join(map(str, pids))],
                            capture_output=True, text=True)
    for line in result.stdout.splitlines():
        marker = line.find("127.0.0.1:")
        if marker >= 0 and "(LISTEN)" in line:
            digits = line[marker + len("127.0.0.1:"):].split()[0]
            if digits.isdigit():
                return int(digits)
    return None


def alive(pid: int) -> bool:
    """Treat zombies as gone; os.kill(pid, 0) still succeeds for unreaped zombies."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    state = result.stdout.strip()
    return bool(state) and not state.startswith("Z")


def request_quit(app_pid: int, app: Path) -> str:
    # Accept both the supplied and canonical path forms: macOS may report /private/... for /tmp/...
    result = subprocess.run(
        ["osascript", "-l", "JavaScript", "-e", TERMINATE_SCRIPT,
         str(app_pid), str(app), str(app.resolve())],
        capture_output=True, text=True, timeout=10,
    )
    stdout = result.stdout.strip()
    if result.returncode != 0:
        raise RuntimeError(f"Precise terminate request failed: {(result.stderr or result.stdout).strip() or result.returncode}")
    if not stdout:
        raise RuntimeError(f"Precise terminate returned no verdict: {result.stderr.strip()}")
    return stdout.splitlines()[-1]


def kill_own_group(pid: int) -> None:
    try:
        group = os.getpgid(pid)
    except ProcessLookupError:
        return
    # Never signal the smoke-test runner's own process group by accident.
    if group == os.getpgid(0):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return
    try:
        os.killpg(group, signal.SIGKILL)
    except ProcessLookupError:
        pass


def capture_window(pid: int, target: Path, log_path: Path) -> None:
    """Capture the launched window with the OS, not with app-side script execution.

    `screencapture -l <windowid>` needs the CoreGraphics window id, which is resolved here
    by pid so no other window of the desktop can be captured by accident.
    """
    script = r"""
import sys
from Quartz import CGWindowListCopyWindowInfo, kCGWindowListOptionAll, kCGWindowOwnerPID, kCGNullWindowID
pid = int(sys.argv[1])
for window in CGWindowListCopyWindowInfo(kCGWindowListOptionAll, kCGNullWindowID):
    if window.get(kCGWindowOwnerPID) == pid and window.get('kCGWindowLayer', 1) == 0:
        print(int(window['kCGWindowNumber']))
        break
"""
    deadline = time.monotonic() + 20
    last_error = "no window id"
    while time.monotonic() < deadline:
        try:
            result = subprocess.run([sys.executable, "-c", script, str(pid)],
                                    capture_output=True, text=True, timeout=10)
            window_id = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
            if window_id.isdigit():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.unlink(missing_ok=True)
                capture = subprocess.run(["screencapture", "-x", "-o", "-l", window_id, str(target)],
                                         capture_output=True, text=True)
                if capture.returncode == 0 and target.exists() and target.stat().st_size > 0:
                    print(f"SELF_CAPTURE_OK={{\"path\":\"{target}\",\"bytes\":{target.stat().st_size},\"method\":\"screencapture\"}}", flush=True)
                    return
                last_error = capture.stderr.strip() or "screencapture produced no file"
            else:
                last_error = result.stderr.strip() or "window id not found"
        except Exception as exc:  # pragma: no cover - platform tooling
            last_error = str(exc)
        time.sleep(0.4)
    raise RuntimeError(f"External window capture failed ({last_error}); see {log_path}")


def run(app: Path, count: int, screenshot: Path | None = None) -> dict:
    if platform.system() != "Darwin":
        raise RuntimeError("Packaged .app smoke testing currently requires macOS")
    executable = app / "Contents" / "MacOS" / "bond-observatory"
    prefix = str(app / "Contents" / "MacOS" / "bond-observatory-sidecar")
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
            # Release builds intentionally cannot execute a webview self-capture hook, so the
            # screenshot is taken by the OS (window id) instead of asking the app to do it.
            process = subprocess.Popen([str(executable)], env=run_environment, stdout=log,
                                       stderr=subprocess.STDOUT, start_new_session=True)
            launched = list(sidecar_pids(process.pid, prefix))
            known_sidecars: set[int] = set(launched)
            health_seconds = None
            quit_seconds = None
            port = None
            try:
                while time.monotonic() - started < 10:
                    if process.poll() is not None:
                        raise RuntimeError(f"Desktop app exited early with {process.returncode}; see {log_path}")
                    known_sidecars.update(sidecar_pids(process.pid, prefix))
                    port = listening_port(sorted(known_sidecars))
                    if port:
                        break
                    time.sleep(0.1)
                if not known_sidecars or not port:
                    raise RuntimeError("Packaged sidecar did not expose a dynamic loopback port within 10 seconds")
                response = httpx.get(f"http://127.0.0.1:{port}/api/health", trust_env=False, timeout=2)
                if response.status_code != 200 or response.json()["bond_count"] != 24:
                    raise RuntimeError(f"Packaged dynamic-port health failed: {response.status_code} {response.text}")
                health_seconds = round(time.monotonic() - started, 3)
                time.sleep(0.5)  # allow Tauri to reveal the window after its own health handshake
                known_sidecars.update(sidecar_pids(process.pid, prefix))
                if index == 0 and screenshot:
                    capture_window(process.pid, screenshot, log_path)

                quit_started = time.monotonic()
                verdict = ""
                for _ in range(3):
                    verdict = request_quit(process.pid, app)
                    if verdict == "requested":
                        break
                    if verdict.startswith("mismatch"):
                        raise RuntimeError(f"Refusing to quit a different application instance: {verdict}")
                    if verdict == "missing":
                        raise RuntimeError(f"Smoke app pid {process.pid} disappeared before the quit request")
                    time.sleep(0.5)
                if verdict != "requested":
                    raise RuntimeError(f"Precise quit was not accepted for pid {process.pid}: {verdict or 'no response'}")
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired as exc:
                    raise RuntimeError(f"Desktop app pid {process.pid} ignored the precise quit within 10 seconds") from exc
                quit_seconds = round(time.monotonic() - quit_started, 3)
                if process.returncode != 0:
                    raise RuntimeError(f"Desktop app returned {process.returncode}")

                deadline = time.monotonic() + 2
                while any(alive(pid) for pid in known_sidecars) and time.monotonic() < deadline:
                    time.sleep(0.05)
                remaining = sorted(pid for pid in known_sidecars if alive(pid))
                leftover = sorted(pid for pid in descendants(process.pid, ps_table()) if pid not in known_sidecars)
                if remaining or leftover:
                    raise RuntimeError(f"Residual processes after desktop quit: {remaining + leftover}")
                with sqlite3.connect(data / "observatory_v2.sqlite") as connection:
                    if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise RuntimeError("Desktop database failed quick_check")
                    bonds = connection.execute("SELECT count(*) FROM bonds").fetchone()[0]
                runs.append({"restart": index + 1, "exit_code": process.returncode, "dynamic_port": port,
                             "health_status": response.json()["status"], "remaining_sidecars": 0,
                             "bond_count": bonds, "health_seconds": health_seconds,
                             "quit_seconds": quit_seconds, "seconds": round(time.monotonic() - started, 3)})
            finally:
                # Cleanup is limited to this launch: the app's own process group and the sidecar
                # processes discovered as its descendants. Other instances of the same bundle are
                # never scanned or signalled.
                for pid in known_sidecars:
                    if alive(pid):
                        kill_own_group(pid)
                if process.poll() is None:
                    kill_own_group(process.pid)
                    process.wait(timeout=3)
                for pid in known_sidecars:
                    if alive(pid):
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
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
