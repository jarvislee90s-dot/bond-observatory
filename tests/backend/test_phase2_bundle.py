from __future__ import annotations

"""Packaging contract tests: the frozen sidecar must contain what the providers import.

These are static checks. They cannot prove the frozen binary works — the PyInstaller build
and the three-start smoke test in the delivery doc do that — but they fail fast when a new
runtime import is added without a hook entry, which is the failure mode that produces a
mysteriously broken release build.
"""

import ast
import plistlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _hook_strings() -> set[str]:
    hook = (ROOT / "backend" / "pyinstaller_hooks" / "hook-workflow.py").read_text(encoding="utf-8")
    return {node.value for node in ast.walk(ast.parse(hook))
            if isinstance(node, ast.Constant) and isinstance(node.value, str)}


def test_workflow_hook_lists_every_phase2_kernel():
    names = _hook_strings()
    required = {
        "workflow.curve_chinabond",
        "workflow.dm_source",
        "workflow.wind_source",
        "workflow.exercise_balance",
        "workflow.normalize",
        "workflow.vendor.dm_history_mcp.client",
        "workflow.vendor.dm_history_mcp.collector",
        "workflow.vendor.dm_history_mcp.valuation",
        "workflow.vendor.dm_history_mcp.browser_bootstrap",
        "workflow.vendor.wind_excel_fetch.core",
        "workflow.vendor.wind_excel_fetch.excel",
    }
    missing = required - names
    assert not missing, f"hook-workflow.py is missing {sorted(missing)}"


def test_sidecar_spec_includes_crypto_and_provider_modules():
    spec = (ROOT / "backend" / "bond_observatory_sidecar.spec").read_text(encoding="utf-8")
    for module in ("cryptography", "backend.app.providers.dm_credentials",
                   "backend.app.providers.dm_cdp", "backend.app.providers.dm_provider",
                   "backend.app.providers.wind_provider", "backend.app.services.import_runner",
                   "backend.app.services.wind_template_importer", "backend.app.services.curve_sync"):
        assert module in spec, module
    # Windows-only COM modules must be conditional, never unconditional.
    assert "if os.name == \"nt\":" in spec
    # Production collection must not ship Playwright.
    assert "playwright" in spec and "excludes" in spec


def test_apple_automation_usage_description_is_declared():
    plist = plistlib.loads((ROOT / "src-tauri" / "Info.plist").read_bytes())
    description = plist.get("NSAppleEventsUsageDescription", "")
    assert description.strip()
    assert "Excel" in description


def test_no_playwright_selenium_or_keyring_in_production_paths():
    """The frozen invariants forbid these in the collection path (tests may still use them)."""
    forbidden = ("playwright", "selenium", "puppeteer", "keyring")
    offenders = []
    for folder in (ROOT / "backend" / "app", ROOT / "backend" / "sidecar_entry.py"):
        paths = folder.rglob("*.py") if folder.is_dir() else [folder]
        for path in paths:
            text = path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(text)
            for node in ast.walk(tree):
                module = None
                if isinstance(node, ast.Import):
                    module = node.names[0].name
                elif isinstance(node, ast.ImportFrom) and node.module:
                    module = node.module
                if module and any(module == name or module.startswith(name + ".") for name in forbidden):
                    offenders.append(f"{path.relative_to(ROOT)}: {module}")
    assert not offenders, offenders


def test_round5_provider_and_service_modules_are_listed_for_freezing():
    spec = (ROOT / "backend" / "bond_observatory_sidecar.spec").read_text(encoding="utf-8")
    for module in ("backend.app.providers.issuer_pool", "backend.app.services.issuer_context",
                   "backend.app.services.issuer_snapshot", "backend.app.services.runtime_guard"):
        assert module in spec, module
