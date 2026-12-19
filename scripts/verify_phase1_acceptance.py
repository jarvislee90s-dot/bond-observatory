from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "site" / "app"
TMP = ROOT / ".tmp"
LOGS = TMP / "acceptance-logs"
DEFAULT_BASELINE = "9cf195055450f2412034e09c37f74b247de12340"
PROTECTED_BASELINE_FILES = (
    "backend/resources/golden_observatory.sqlite",
    "backend/resources/golden_observatory.sqlite.sha256",
    "backend/resources/golden_manifest.json",
    "backend/resources/fallback_calendar.json",
)
LEGACY_TEST_DIRS = (
    "site/app/src/content/shared/observatory",
    "site/app/tests",
)
SKIP_SUMMARY = (re.compile(r"\b(\d+)\s+skipped\b", re.I), re.compile(r"\bskipped\s+(\d+)\b", re.I))
TMP.mkdir(exist_ok=True)
LOGS.mkdir(exist_ok=True)
RESULTS: list[dict] = []
OPTIONAL_RESULTS: list[dict] = []
SKIPPED_STEPS: list[str] = []


def tool(name: str) -> str:
    """Resolve a CLI tool, including Windows npm.cmd/rustc.exe resolution."""
    resolved = shutil.which(name)
    return resolved or name


def venv_python() -> Path:
    if os.name == "nt":
        candidates = (ROOT / ".venv" / "Scripts" / "python.exe", ROOT / ".venv" / "Scripts" / "python")
    else:
        candidates = (ROOT / ".venv" / "bin" / "python",)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return Path(sys.executable)


def display_path(path: Path | str) -> str:
    try:
        return str(Path(path).relative_to(ROOT))
    except ValueError:
        return str(path)


def git(*arguments: str) -> str:
    return subprocess.check_output(["git", "--no-pager", *arguments], cwd=ROOT, text=True).strip()


def resolve_baseline(value: str) -> str:
    try:
        resolved = subprocess.check_output(
            ["git", "--no-pager", "rev-parse", "--verify", f"{value}^{{commit}}"],
            cwd=ROOT, text=True, stderr=subprocess.DEVNULL,
        ).strip()
    except subprocess.CalledProcessError as exc:
        raise AssertionError(f"Baseline revision is not available in this worktree: {value}") from exc
    if not re.fullmatch(r"[0-9a-f]{40,64}", resolved):
        raise AssertionError(f"Baseline did not resolve to a full commit SHA: {value} -> {resolved}")
    return resolved


def legacy_tests_at(baseline: str) -> list[str]:
    """Legacy tests come from the baseline tree, never from the current worktree."""
    listing = git("ls-tree", "-r", "--name-only", baseline, "--", *LEGACY_TEST_DIRS).splitlines()
    return sorted({
        path for path in listing
        if path.endswith(".test.mjs") and str(PurePosixPath(path).parent) in LEGACY_TEST_DIRS
    })


def changed_since(baseline: str, paths: tuple[str, ...] | list[str]) -> list[str]:
    """Compare a baseline commit with the actual working tree (committed + staged + unstaged)."""
    if not paths:
        return []
    output = git("diff", "--name-only", "--no-ext-diff", "--no-textconv", baseline, "--", *paths)
    return [path for path in output.splitlines() if path]


def verify_immutable_baseline(baseline: str) -> dict:
    resolved = resolve_baseline(baseline)
    legacy = legacy_tests_at(resolved)
    if not legacy:
        raise AssertionError(f"Baseline {resolved} lists no legacy front-end tests")
    protected_changed = changed_since(resolved, PROTECTED_BASELINE_FILES)
    legacy_changed = changed_since(resolved, legacy)
    missing_protected = [path for path in PROTECTED_BASELINE_FILES if not (ROOT / path).is_file()]
    problems = []
    if protected_changed:
        problems.append(f"protected baseline changed: {protected_changed}")
    if missing_protected:
        problems.append(f"protected baseline missing: {missing_protected}")
    if legacy_changed:
        problems.append(f"legacy tests changed or removed: {legacy_changed}")
    if problems:
        raise AssertionError("; ".join(problems))
    return {
        "baseline": resolved,
        "protected_files_unchanged": len(PROTECTED_BASELINE_FILES),
        "legacy_test_files_unchanged": len(legacy),
        "legacy_test_files": legacy,
    }


def free_port() -> int:
    with socket.socket() as stream:
        stream.bind(("127.0.0.1", 0))
        return stream.getsockname()[1]


def record(name, status, command="", seconds=0, log="", optional=False):
    entry = {"name": name, "status": status, "command": command,
             "seconds": round(seconds, 3), "log": log}
    (OPTIONAL_RESULTS if optional else RESULTS).append(entry)
    print(f"[{status}] {name} ({seconds:.2f}s)", flush=True)


def record_skip(name: str, reason: str):
    SKIPPED_STEPS.append(name)
    record(name, "SKIP", reason)


def run(name: str, command: list[str], *, cwd: Path = ROOT, env=None, timeout=900,
        no_skips: bool = False, require_files: tuple[Path, ...] = (), optional: bool = False):
    printable = " ".join(str(part) for part in command)
    print(f"\n>>> {name}\n{printable}", flush=True)
    started = time.monotonic()
    safe_name = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")
    index = len(RESULTS) + len(OPTIONAL_RESULTS) + 1
    log_path = LOGS / f"{index:02d}-{safe_name}.log"
    data_dir = TMP / "acceptance-data" / f"{index:02d}-{safe_name}"
    shutil.rmtree(data_dir, ignore_errors=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    environment = os.environ.copy()
    for key in ("BOND_OBS_STRESS_DB", "BOND_OBS_SIDECAR_BIN", "BOND_OBS_E2E_STRESS_DB",
                "BOND_OBS_E2E_PORT", "BOND_OBS_E2E_WEB_PORT"):
        environment.pop(key, None)
    # Every step gets its own data directory so no check can read or write another's database.
    environment.update({"BOND_OBS_DATA_DIR": str(data_dir), "PYTHONPATH": str(ROOT)})
    if env:
        environment.update({key: str(value) for key, value in env.items()})
    try:
        with log_path.open("w") as log:
            completed = subprocess.run([str(part) for part in command], cwd=cwd, env=environment,
                                       stdout=log, stderr=subprocess.STDOUT, text=True, timeout=timeout)
        output = log_path.read_text(errors="replace")
        print(output[-5000:], flush=True)
        passed = completed.returncode == 0
        reasons = []
        if passed and no_skips:
            # pytest reports "N skipped", node --test reports "skipped N"; patterns are mutually
            # exclusive, so summing covers both formats without double-counting.
            skipped = sum(int(count) for pattern in SKIP_SUMMARY for count in pattern.findall(output))
            if skipped:
                passed = False
                reasons.append(f"{skipped} test(s) skipped; skipped checks cannot count as a complete pass")
        missing = [display_path(path) for path in require_files if not Path(path).exists()]
        if passed and missing:
            passed = False
            reasons.append(f"required output missing: {missing}")
        status = "PASS" if passed else "FAIL"
        record(name, status, printable, time.monotonic() - started, display_path(log_path), optional=optional)
        for reason in reasons:
            print(f"{name}: {reason}", flush=True)
        return passed
    except (subprocess.TimeoutExpired, OSError) as exc:
        log_path.write_text(str(exc))
        record(name, "FAIL", printable, time.monotonic() - started, display_path(log_path), optional=optional)
        print(f"{name}: {exc}", flush=True)
        return False


def static_audit(baseline: str) -> dict:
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
    baseline_summary = verify_immutable_baseline(baseline)
    tracked = git("ls-files").splitlines()
    bad_artifacts = [path for path in tracked if path.startswith(".tmp/") or ("stress" in path and ".sqlite" in path)]
    if bad_artifacts:
        raise AssertionError(f"Temporary stress artifacts tracked: {bad_artifacts}")
    return {"bundle_files_scanned": scanned, **baseline_summary}


def audit_step(baseline: str):
    started = time.monotonic()
    try:
        summary = static_audit(baseline)
        log = LOGS / "static-audit.json"
        log.write_text(json.dumps(summary, indent=2))
        record("static isolation and immutable-baseline audit", "PASS", "python scripts/verify_phase1_acceptance.py (internal audit)",
               time.monotonic() - started, display_path(log))
        print(json.dumps(summary), flush=True)
        return True
    except Exception as exc:
        record("static isolation and immutable-baseline audit", "FAIL", "internal audit", time.monotonic() - started)
        print(str(exc), flush=True)
        return False


def host_target() -> tuple[str | None, str | None]:
    try:
        triple = subprocess.check_output([tool("rustc"), "-vV"], text=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        return None, f"rustc host target unavailable: {exc}"
    for line in triple.splitlines():
        if line.startswith("host:"):
            return line.split(":", 1)[1].strip(), None
    return None, "rustc -vV did not report a host target"


def artifact_step(paths: list[Path], unresolved: list[str]) -> bool:
    started = time.monotonic()
    missing = [display_path(path) for path in paths if not path.exists()]
    problems = [*unresolved, *[f"missing {path}" for path in missing]]
    status = "FAIL" if problems else "PASS"
    record("required acceptance artifacts present", status, "; ".join(problems) or "all present",
           time.monotonic() - started)
    for problem in problems:
        print(f"required acceptance artifacts present: {problem}", flush=True)
    return not problems


def main() -> int:
    parser = argparse.ArgumentParser(description="Bond Observatory Phase 1 end-to-end acceptance")
    parser.add_argument("--baseline", default=DEFAULT_BASELINE,
                        help="Commit used for immutable-baseline and legacy-test comparison "
                             f"(default: {DEFAULT_BASELINE})")
    parser.add_argument("--skip-desktop", action="store_true",
                        help="Explicitly skip the packaged GUI smoke test; the run cannot report a complete pass")
    parser.add_argument("--with-npm-audit", action="store_true",
                        help="Opt in to the network-dependent `npm audit` registry upload, recorded separately")
    parser.add_argument("--python", type=Path, help="Python interpreter for backend/script steps")
    parser.add_argument("--sidecar-bin", type=Path, help="Prebuilt sidecar binary override")
    parser.add_argument("--app", type=Path, help="Packaged .app override for the desktop smoke test")
    args = parser.parse_args()

    python = args.python.resolve() if args.python else venv_python()
    npm = tool("npm")
    stress = TMP / "stress_50k.sqlite"
    try:
        baseline = resolve_baseline(args.baseline)
    except AssertionError as exc:
        baseline = args.baseline
        print(str(exc), flush=True)

    host, host_error = host_target()
    if args.sidecar_bin:
        sidecar = args.sidecar_bin.resolve()
        host_error = None
    elif host:
        sidecar = ROOT / "src-tauri" / "binaries" / f"bond-observatory-sidecar-{host}{'.exe' if os.name == 'nt' else ''}"
    else:
        sidecar = None
    app_bundle = (args.app or (ROOT / "src-tauri" / "target" / "release" / "bundle" / "macos" / "Bond Observatory.app")).resolve()
    desktop_enabled = platform.system() == "Darwin" and not args.skip_desktop

    ok = run("golden fixture and fallback calendar", [python, "scripts/build_golden_fixture.py", "--verify-only"])
    ok = run("generate isolated 50k stress database",
             [python, "scripts/gen_stress_catalog.py", "--out", stress, "--count", "50000", "--seed", "20261206"]) and ok
    backend_env = {"BOND_OBS_STRESS_DB": str(stress)}
    if sidecar:
        backend_env["BOND_OBS_SIDECAR_BIN"] = str(sidecar)
    ok = run("backend full tests including 50k and three sidecar restarts",
             [python, "-m", "pytest", "tests/backend", "-q"], env=backend_env, no_skips=True) and ok
    ok = run("local production build", [npm, "run", "build:local"], cwd=APP,
             require_files=(APP / "dist-local" / "index.local.html",)) and ok
    ok = run("cloud production build", [npm, "run", "build:cloud"], cwd=APP,
             require_files=(APP / "dist-cloud" / "index.cloud.html",)) and ok
    ok = run("all existing and new JavaScript tests", [npm, "test"], cwd=APP, no_skips=True) and ok

    artifacts = [APP / "dist-local" / "index.local.html", APP / "dist-cloud" / "index.cloud.html"]
    unresolved = [host_error] if host_error and not sidecar else []
    if sidecar:
        artifacts.append(sidecar)
    if desktop_enabled:
        artifacts.append(app_bundle)
    ok = artifact_step(artifacts, unresolved) and ok

    if args.with_npm_audit:
        # Explicit network opt-in only. The result is recorded separately and never changes the
        # local acceptance verdict, because registry availability is outside this repository.
        run("npm registry audit (opt-in, recorded separately)", [npm, "audit"], cwd=APP,
            timeout=300, optional=True)

    ok = audit_step(baseline) and ok
    ok = run("Rust port token and desktop compilation tests",
             [tool("cargo"), "test", "--manifest-path", "src-tauri/Cargo.toml"]) and ok
    e2e_env = {"BOND_OBS_E2E_PORT": str(free_port()), "BOND_OBS_E2E_WEB_PORT": str(free_port())}
    ok = run("Chromium Phase 1 workflows", [npm, "run", "test:e2e"], cwd=APP, env=e2e_env, no_skips=True) and ok
    stress_e2e_env = {"BOND_OBS_E2E_PORT": str(free_port()), "BOND_OBS_E2E_WEB_PORT": str(free_port()),
                      "BOND_OBS_E2E_STRESS_DB": str(stress)}
    ok = run("Chromium 50k pagination and main-thread performance", [npm, "run", "test:e2e:stress"],
             cwd=APP, env=stress_e2e_env, no_skips=True) and ok
    if args.skip_desktop:
        record_skip("packaged desktop three-restart smoke", "--skip-desktop requested")
    elif platform.system() == "Darwin":
        ok = run("packaged desktop three-restart smoke",
                 [python, "scripts/desktop_app_smoke.py", "--count", "3", "--app", app_bundle]) and ok
    else:
        record_skip("packaged desktop GUI smoke", "no automated GUI smoke driver on this platform")

    overall = "FAIL" if not ok else ("INCOMPLETE" if SKIPPED_STEPS else "PASS")
    report = {
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "branch": git("branch", "--show-current"),
        "head": git("rev-parse", "HEAD"),
        "baseline": baseline,
        "platform": platform.platform(), "status": overall, "results": RESULTS,
        "optional": OPTIONAL_RESULTS, "skipped_steps": SKIPPED_STEPS,
        "required_artifacts": [display_path(path) for path in artifacts],
        "notes": [
            "Immutable baseline and legacy-test checks compare the baseline commit with the actual "
            "working tree, so committed, staged and unstaged changes are all detected; legacy tests are "
            "listed from the baseline tree and new tests are not treated as legacy tests.",
            "A missing required artifact or any skipped test/step makes the overall status INCOMPLETE or FAIL; "
            "only an all-PASS run reports a complete pass.",
            "npm audit is never run implicitly because it uploads dependency metadata to the npm registry; "
            "pass --with-npm-audit to opt in and record it separately.",
            "Each step receives a fresh BOND_OBS_DATA_DIR under .tmp/acceptance-data; inherited test knobs "
            "and data directories are cleared.",
            "The immutable checked-in calendar starts 2025-01-01, although an older plan sentence says "
            "2019-01-01; baseline files were not rewritten.",
            "Only the current host architecture is exercised; Windows installer and Windows Job Object "
            "behavior require a Windows runner.",
        ],
    }
    path = TMP / "phase1-acceptance-report.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nOverall: {overall}; report: {path}", flush=True)
    if overall == "PASS":
        return 0
    return 2 if overall == "INCOMPLETE" else 1


if __name__ == "__main__":
    raise SystemExit(main())
