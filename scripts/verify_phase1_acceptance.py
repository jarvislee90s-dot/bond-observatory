from __future__ import annotations

import argparse
import json
import os
import platform
import re
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "site" / "app"
TMP = ROOT / ".tmp"
LOGS = TMP / "acceptance-logs"
TMP.mkdir(exist_ok=True)
LOGS.mkdir(exist_ok=True)
RESULTS = []


def free_port() -> int:
    with socket.socket() as stream:
        stream.bind(("127.0.0.1", 0))
        return stream.getsockname()[1]


def record(name, status, command="", seconds=0, log=""):
    RESULTS.append({"name": name, "status": status, "command": command,
                    "seconds": round(seconds, 3), "log": log})
    print(f"[{status}] {name} ({seconds:.2f}s)", flush=True)


def run(name: str, command: list[str], *, cwd=ROOT, env=None, timeout=900):
    printable = " ".join(str(part) for part in command)
    print(f"\n>>> {name}\n{printable}", flush=True)
    started = time.monotonic()
    safe_name = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")
    log_path = LOGS / f"{len(RESULTS) + 1:02d}-{safe_name}.log"
    environment = os.environ.copy()
    environment.update({"BOND_OBS_DATA_DIR": str(TMP / "acceptance-data"), "PYTHONPATH": str(ROOT)})
    if env:
        environment.update(env)
    try:
        with log_path.open("w") as log:
            completed = subprocess.run([str(part) for part in command], cwd=cwd, env=environment,
                                       stdout=log, stderr=subprocess.STDOUT, text=True, timeout=timeout)
        output = log_path.read_text(errors="replace")
        print(output[-5000:], flush=True)
        status = "PASS" if completed.returncode == 0 else "FAIL"
        record(name, status, printable, time.monotonic() - started, str(log_path.relative_to(ROOT)))
        return completed.returncode == 0
    except (subprocess.TimeoutExpired, OSError) as exc:
        log_path.write_text(str(exc))
        record(name, "FAIL", printable, time.monotonic() - started, str(log_path.relative_to(ROOT)))
        print(f"{name}: {exc}", flush=True)
        return False


def static_audit() -> dict:
    forbidden = re.compile(r"chatgpt|DataAppShell|useDataApp|data-app-snapshot-sha256", re.I)
    cloud_forbidden = re.compile(r"数据集浏览器|云端发布控制台|管理员|import_plans|localApiAdapter")
    hex_color = re.compile(r"#([0-9a-fA-F]{3,8})\b")
    scanned = 0
    for directory in (APP / "dist-local", APP / "dist-cloud"):
        if not directory.is_dir():
            raise AssertionError(f"Missing build directory: {directory}")
        for path in directory.rglob("*"):
            if path.is_file() and path.suffix in (".html", ".js", ".css", ".svg"):
                text = path.read_text(errors="replace")
                scanned += 1
                if forbidden.search(text):
                    raise AssertionError(f"Third-party identifier in {path}")
                if directory.name == "dist-cloud" and cloud_forbidden.search(text):
                    raise AssertionError(f"Local-only identifier in cloud bundle: {path}")
    for path in (APP / "src" / "content").rglob("*"):
        if path.is_file() and path.suffix in (".js", ".jsx", ".css", ".mjs"):
            if hex_color.search(path.read_text()):
                raise AssertionError(f"Hardcoded content color: {path}")
    for path in (APP / "src").rglob("*"):
        if path.is_file() and path.suffix in (".js", ".jsx", ".css") and not path.name.endswith(".test.mjs"):
            text = path.read_text()
            if forbidden.search(text):
                raise AssertionError(f"Third-party source identifier: {path}")
            if re.search(r"sim-bar|tier-legend", text):
                raise AssertionError(f"Wireframe tool layer in production: {path}")
    protected = ["backend/resources/golden_observatory.sqlite", "backend/resources/golden_observatory.sqlite.sha256",
                 "backend/resources/golden_manifest.json", "backend/resources/fallback_calendar.json"]
    old_tests = subprocess.check_output(["git", "ls-files", "site/app/src/content/shared/observatory/*.test.mjs", "site/app/tests/*.test.mjs"], cwd=ROOT, text=True).splitlines()
    changed = subprocess.check_output(["git", "diff", "--name-only", "--", *protected, *old_tests], cwd=ROOT, text=True).splitlines()
    if changed:
        raise AssertionError(f"Protected baseline or legacy tests changed: {changed}")
    tracked = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).splitlines()
    bad_artifacts = [path for path in tracked if path.startswith(".tmp/") or ("stress" in path and ".sqlite" in path)]
    if bad_artifacts:
        raise AssertionError(f"Temporary stress artifacts tracked: {bad_artifacts}")
    return {"bundle_files_scanned": scanned, "protected_files_unchanged": len(protected), "legacy_test_files_unchanged": len(old_tests)}


def audit_step():
    started = time.monotonic()
    try:
        summary = static_audit()
        log = LOGS / "static-audit.json"
        log.write_text(json.dumps(summary, indent=2))
        record("static isolation and immutable-baseline audit", "PASS", "python scripts/verify_phase1_acceptance.py (internal audit)",
               time.monotonic() - started, str(log.relative_to(ROOT)))
        print(json.dumps(summary), flush=True)
        return True
    except Exception as exc:
        record("static isolation and immutable-baseline audit", "FAIL", "internal audit", time.monotonic() - started)
        print(str(exc), flush=True)
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Bond Observatory Phase 1 end-to-end acceptance")
    parser.add_argument("--skip-desktop", action="store_true", help="Explicitly skip the packaged GUI smoke test and record SKIP")
    args = parser.parse_args()
    python = ROOT / ".venv" / "bin" / ("python.exe" if os.name == "nt" else "python")
    if not python.exists():
        python = Path(sys.executable)
    triple = subprocess.check_output(["rustc", "-vV"], text=True)
    host = next(line.split(":", 1)[1].strip() for line in triple.splitlines() if line.startswith("host:"))
    binary = ROOT / "src-tauri" / "binaries" / f"bond-observatory-sidecar-{host}{'.exe' if os.name == 'nt' else ''}"
    stress = TMP / "stress_50k.sqlite"

    ok = run("golden fixture and fallback calendar", [python, "scripts/build_golden_fixture.py", "--verify-only"])
    ok = run("generate isolated 50k stress database", [python, "scripts/gen_stress_catalog.py", "--out", stress, "--count", "50000", "--seed", "20261206"]) and ok
    backend_env = {"BOND_OBS_STRESS_DB": str(stress), "BOND_OBS_SIDECAR_BIN": str(binary)}
    ok = run("backend full tests including 50k and three sidecar restarts", [python, "-m", "pytest", "tests/backend", "-q"], env=backend_env) and ok
    ok = run("local production build", ["npm", "run", "build:local"], cwd=APP) and ok
    ok = run("cloud production build", ["npm", "run", "build:cloud"], cwd=APP) and ok
    ok = run("all existing and new JavaScript tests", ["npm", "test"], cwd=APP) and ok
    ok = run("dependency security audit", ["npm", "audit"], cwd=APP) and ok
    ok = audit_step() and ok
    ok = run("Rust port token and desktop compilation tests", ["cargo", "test", "--manifest-path", "src-tauri/Cargo.toml"]) and ok
    e2e_env = {"BOND_OBS_E2E_PORT": str(free_port()), "BOND_OBS_E2E_WEB_PORT": str(free_port())}
    ok = run("Chromium Phase 1 workflows", ["npm", "run", "test:e2e"], cwd=APP, env=e2e_env) and ok
    stress_e2e_env = {"BOND_OBS_E2E_PORT": str(free_port()), "BOND_OBS_E2E_WEB_PORT": str(free_port()),
                      "BOND_OBS_E2E_STRESS_DB": str(stress)}
    ok = run("Chromium 50k pagination and main-thread performance", ["npm", "run", "test:e2e:stress"], cwd=APP, env=stress_e2e_env) and ok
    if args.skip_desktop:
        record("packaged desktop three-restart smoke", "SKIP", "--skip-desktop")
    elif platform.system() == "Darwin":
        ok = run("packaged desktop three-restart smoke", [python, "scripts/desktop_app_smoke.py", "--count", "3"]) and ok
    else:
        record("packaged desktop GUI smoke", "SKIP", "No automated GUI smoke driver on this platform")

    report = {
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "branch": subprocess.check_output(["git", "branch", "--show-current"], cwd=ROOT, text=True).strip(),
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "platform": platform.platform(), "status": "PASS" if ok else "FAIL", "results": RESULTS,
        "notes": [
            "The immutable checked-in calendar starts 2025-01-01, although an older plan sentence says 2019-01-01; baseline files were not rewritten.",
            "Only the current host architecture is exercised; Windows installer and Windows Job Object behavior require a Windows runner.",
        ],
    }
    path = TMP / "phase1-acceptance-report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nOverall: {report['status']}; report: {path}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
