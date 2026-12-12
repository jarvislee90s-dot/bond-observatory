from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
hiddenimports = ["workflow.exercise_balance", "workflow.normalize"]
datas = [(str(ROOT / "workflow" / "term_portions.json"), "workflow")]
