from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# The sidecar imports the mature workflow kernels at runtime (arcsearch/import paths are not
# static from backend/app), so every module the phase-2 providers touch is listed here.
# Keeping the list explicit is what prevents the old CLI, its private .dm config and any
# local data directory from being bundled by accident.
hiddenimports = [
    "workflow.exercise_balance",
    "workflow.normalize",
    "workflow.dm_source",
    "workflow.curve_chinabond",
    "workflow.curve_source",
    "workflow.wind_source",
    "workflow.vendor.dm_history_mcp.client",
    "workflow.vendor.dm_history_mcp.collector",
    "workflow.vendor.dm_history_mcp.valuation",
    "workflow.vendor.dm_history_mcp.signing",
    "workflow.vendor.dm_history_mcp.browser_bootstrap",
    "workflow.vendor.wind_excel_fetch.core",
    "workflow.vendor.wind_excel_fetch.excel",
]
datas = [(str(ROOT / "workflow" / "term_portions.json"), "workflow")]
