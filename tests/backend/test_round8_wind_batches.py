"""Round 8 Group C tests: Wind single-workbook multi-metric batching & cost model (B08-B09)."""
from __future__ import annotations

from contextlib import closing
from datetime import date, timedelta
import shutil
import pytest
from wind_snapshot_fixture import script_snapshot

from backend.app.db.connection import open_connection
from backend.app.paths import resolve_resource_path
from backend.app.providers.gap_planner import BondGapPlan, estimate_plan
from backend.app.providers.wind_batches import plan_wind_batches


def test_b08_batch_packing_68_days_4_metrics_and_edge_cases():
    """B08: 68 days x 4 metrics = 272 formulas -> 5 batches, 1 workbook, 1 control; 61x1 -> 2 batches."""
    days_68 = [(date(2026, 8, 19) + timedelta(days=i)).isoformat() for i in range(68)]
    p68 = BondGapPlan(
        bond_code="2680027.IB", market="IB", action_type="FULL",
        dm_missing_dates=days_68,
        wind_ib_missing_dates=days_68,
        wind_out_missing_dates=days_68,
    )
    sched68 = plan_wind_batches([p68], max_formulas=60, plan_id="p68")
    assert sched68.total_formulas == 272
    assert sched68.total_batches == 5
    assert sched68.workbook_count == 1
    assert sched68.control_batches == 1
    assert [b.formula_count for b in sched68.batches] == [60, 60, 60, 60, 32]

    # 61 single-metric formulas -> 2 batches (60 + 1).
    days_61 = [(date(2026, 8, 1) + timedelta(days=i)).isoformat() for i in range(61)]
    p61 = BondGapPlan(
        bond_code="246519.SH", market="SH", action_type="FULL",
        dm_missing_dates=days_61,
        wind_ib_missing_dates=[],  # SH never schedules IB metrics
        wind_out_missing_dates=days_61,
    )
    sched61 = plan_wind_batches([p61], max_formulas=60, plan_id="p61")
    assert sched61.total_formulas == 61
    assert sched61.total_batches == 2
    assert [b.formula_count for b in sched61.batches] == [60, 1]

    # Multi-bond small gaps pack into 1 batch without waiting.
    small1 = BondGapPlan(bond_code="A.IB", market="IB", action_type="FULL",
                         wind_ib_missing_dates=["2026-11-25"], wind_out_missing_dates=["2026-11-25"])
    small2 = BondGapPlan(bond_code="B.SH", market="SH", action_type="FULL",
                         wind_ib_missing_dates=[], wind_out_missing_dates=["2026-11-25", "2026-11-26"])
    sched_mix = plan_wind_batches([small1, small2], max_formulas=60, plan_id="mix")
    assert sched_mix.total_batches == 1
    assert sched_mix.total_formulas == 6
    assert sched_mix.batches[0].bond_codes == ("A.IB", "B.SH")

    # Zero Wind gaps -> 0 workbooks, 0 control batches.
    zero = BondGapPlan(bond_code="Z.IB", market="IB", action_type="SKIP")
    sched_zero = plan_wind_batches([zero], max_formulas=60, plan_id="zero")
    assert sched_zero.total_batches == 0
    assert sched_zero.workbook_count == 0
    assert sched_zero.control_batches == 0


def test_b09_per_bond_wind_seconds_sum_matches_total_and_marks_exchange_na(tmp_path):
    """B09: Per-bond formula shares sum to total Wind seconds; SH shows IB metrics N/A."""
    work_db = tmp_path / "b09.sqlite"
    shutil.copyfile(resolve_resource_path("golden_observatory.sqlite"), work_db)
    with closing(open_connection(work_db)) as db:
        bonds = [
            {"bond_code": "232480007.IB", "market": "IB", "short_name": "IB券"},
            {"bond_code": "240531.SH", "market": "SH", "short_name": "SH券"},
        ]
        est = estimate_plan(db, bonds, "2026-11-25", "2026-11-26", "DM_WIND", True)

    assert est["wind_batches_total"] >= 1
    assert est["wind_workbooks"] == 1
    assert est["wind_control_batches"] == 1
    assert sum(p["wind_seconds"] for p in est["plans"]) == pytest.approx(est["wind_seconds"], abs=0.05)
    sh_plan = next(p for p in est["plans"] if p["bond_code"] == "240531.SH")
    assert sh_plan["wind_ib_applicable"] is False


def test_b08_single_workbook_session_and_snapshot_validation():
    """B08: WindBatchSession opens 1 workbook, runs 1 control + 5 batches for 68x4, validates snapshots."""
    from backend.app.providers.wind_base import WindDriverUnavailableError
    from backend.app.providers.wind_mac import (
        MacOsAppleScriptWindDriver,
        WindBatchSession,
        build_batch_matrix,
        parse_batch_snapshot,
    )

    days_68 = [(date(2026, 8, 19) + timedelta(days=i)).isoformat() for i in range(68)]
    p68 = BondGapPlan(
        bond_code="2680027.IB", market="IB", action_type="FULL",
        dm_missing_dates=days_68, wind_ib_missing_dates=days_68, wind_out_missing_dates=days_68,
    )
    sched = plan_wind_batches([p68], max_formulas=60, plan_id="s68")
    m0 = build_batch_matrix(sched.batches[0])
    assert m0["row_count"] == 15
    assert "b_dq_avgprice(A2,B2,1)" in m0["formulas"]
    assert "b_info_outstandingbalance(A2,B2)" in m0["formulas"]

    # Reject mismatched batch_id, short rows, wrong key, or loading cell.
    with pytest.raises(WindDriverUnavailableError, match="WIND_BATCH_ID_MISMATCH"):
        parse_batch_snapshot("BATCH::wrong-id\n", sched.batches[0])
    with pytest.raises(WindDriverUnavailableError, match="WIND_BATCH_ROW_COUNT_MISMATCH"):
        parse_batch_snapshot(f"BATCH::{sched.batches[0].batch_id}\n2680027.IB\t2026-08-19\t100\t10\t10\t300\n", sched.batches[0])

    single_sched = plan_wind_batches([
        BondGapPlan(bond_code="2680027.IB", market="IB", action_type="FULL",
                    wind_ib_missing_dates=["2026-08-19"], wind_out_missing_dates=["2026-08-19"])
    ], max_formulas=60, plan_id="one")
    b1 = single_sched.batches[0]
    with pytest.raises(WindDriverUnavailableError, match="WIND_BATCH_KEY_MISMATCH"):
        parse_batch_snapshot(f"BATCH::{b1.batch_id}\nWRONG.IB\t2026-08-19\t100\t10\t10\t300\n", b1)
    with pytest.raises(WindDriverUnavailableError, match="WIND_CELL_UNCONFIRMED"):
        parse_batch_snapshot(f"BATCH::{b1.batch_id}\n2680027.IB\t2026-08-19\t=b_dq_avgprice(A2,B2,1)::Fetching...\t10\t10\t300\n", b1)

    # Full 68-day session mock: 1 open, 1 control, 5 business batches, 1 close.
    driver = MacOsAppleScriptWindDriver()
    sess = WindBatchSession(driver, "tag-68")
    events = {"open": 0, "close": 0, "batches": []}

    def fake_run(script, *args, timeout=240):
        if "make new workbook" in script:
            events["open"] += 1
            return "BO_TEMP_1.xlsx"
        if "close w saving no" in script:
            events["close"] += 1
            return "CLOSED"
        batch_id, rows_tsv = args[2], args[3]
        events["batches"].append(batch_id)
        out = [f"BATCH::{batch_id}"]
        if batch_id.endswith("-ctrl"):
            out.append("232480007.IB\t2026-10-30\t106.9026\t46000\t491751960\t__BLANK__")
        else:
            for line in rows_tsv.splitlines():
                code, day = line.split("\t")
                out.append(f"{code}\t{day}\t100.5\t1000\t1005000\t300")
        return script_snapshot(args, "\n".join(out))

    sess._run_script = fake_run
    try:
        sess.open_workbook()
        sess.run_control()
        for batch in sched.batches:
            rows = sess.run_batch(batch)
            assert len(rows) == len(batch.rows)
    finally:
        sess.close_workbook()

    assert events["open"] == 1
    assert events["close"] == 1
    assert len(events["batches"]) == 6  # 1 control + 5 business batches


def test_b10_b11_batch_pause_blocks_third_batch_and_exposes_real_progress(tmp_path):
    """B10/B11: Barrier on batch 2 + pause stops batch 3 (0 starts), preserves staging, reports real progress."""
    import threading
    import time
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from backend.app.providers.base import NormalizedBatch
    from backend.app.services import import_engine

    work_db = tmp_path / "b10.sqlite"
    shutil.copyfile(resolve_resource_path("golden_observatory.sqlite"), work_db)
    with closing(open_connection(work_db)) as db:
        # Establish all three windows before confirmation. Widening a confirmed plan must pause.
        db.execute("DELETE FROM dm_valuations WHERE bond_code='232480007.IB' AND trade_date IN ('2026-11-20','2026-11-23','2026-11-25','2026-11-26')")
        db.commit()

    batch2_entered = threading.Event()
    release_batch2 = threading.Event()
    window_calls: list[tuple[str, str]] = []

    class _BarrierDMProvider:
        def fetch(self, query):
            start, end = query["start"], query["end"]
            window_calls.append((start, end))
            if len(window_calls) == 2:
                batch2_entered.set()
                release_batch2.wait(timeout=5.0)
            b = NormalizedBatch()
            for day in (start,) if start == end else (start, end):
                b.dm_valuations.append({
                    "bond_code": "232480007.IB", "trade_date": day, "clean_price": 100.0,
                    "ytm_pct": 2.1, "yte_pct": 2.0, "tenor_years": 3.0,
                    "tenor_source": "DM", "valuation_source": "DM", "source_json": "{}", "imported_at": "t",
                })
            b.valuation_evidence = {"trades_complete": True, "windows": [{"start": start, "end": end, "complete": True}]}
            return b

        def close(self):
            pass

    app = create_app(db_path=work_db, local_token="tok")
    app.state.import_runner._provider_factory = lambda *_: _BarrierDMProvider()
    headers = {"X-Local-Token": "tok"}

    with TestClient(app) as client:
        created = client.post("/api/import/plans", json={
            "bond_codes": ["232480007.IB"],
            "date_start": "2026-11-20",
            "date_end": "2026-11-26",
            "channel_mode": "DM_ONLY",
        }, headers=headers).json()
        plan_id = created["plan_id"]
        client.post(f"/api/import/plans/{plan_id}/start", headers=headers)
        assert batch2_entered.wait(timeout=5.0)

        # B11: mid-execution while bond 1 is not done yet, GET plan exposes real progress!
        snap = client.get(f"/api/import/plans/{plan_id}", headers=headers).json()
        assert snap.get("progress") is not None
        assert snap["progress"]["current_bond"] == "232480007.IB"
        assert snap["progress"]["total_batches"] >= 2

        # B10: pause while batch 2 is in flight -> runner_exiting=True, then release batch 2.
        paused = client.post(f"/api/import/plans/{plan_id}/pause", headers=headers).json()
        assert paused["status"] == "PAUSED_USER"
        release_batch2.set()
        app.state.import_runner.wait_for_exit(timeout=5.0)

        # Batch 3 must NEVER have started!
        assert len(window_calls) == 2

        # Staging exists in checkpoint, and business table did NOT commit partial bond yet.
        with closing(open_connection(work_db)) as db:
            val_20 = db.execute("SELECT 1 FROM dm_valuations WHERE bond_code='232480007.IB' AND trade_date='2026-11-20'").fetchone()
            assert val_20 is None

        # Resume finishes only the remaining batch (batch 3).
        client.post(f"/api/import/plans/{plan_id}/resume", headers=headers)
        for _ in range(50):
            cur = client.get(f"/api/import/plans/{plan_id}", headers=headers).json()
            if cur["status"] == "COMPLETED":
                break
            time.sleep(0.05)
        assert cur["status"] == "COMPLETED"
        assert len(window_calls) == 3

