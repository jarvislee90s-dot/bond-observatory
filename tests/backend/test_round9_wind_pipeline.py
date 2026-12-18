"""Round 9 production Wind pipeline integration & counter-example tests (R01-R04)."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import shutil
import sqlite3
import time

import pytest
from wind_snapshot_fixture import script_snapshot
from fastapi.testclient import TestClient

from backend.app.db.connection import open_connection
from backend.app.main import create_app
from backend.app.paths import resolve_resource_path
from backend.app.providers.base import NormalizedBatch
from backend.app.routers import import_routes
from backend.app.services.selection_token import issue_selection_token


def _prep_db(tmp_path: Path, name: str = "r9.sqlite") -> Path:
    dst = tmp_path / name
    shutil.copyfile(resolve_resource_path("golden_observatory.sqlite"), dst)
    with closing(open_connection(dst)) as db:
        # Ensure IB calendar open days 2026-11-10..2026-12-18 exist (29 weekdays).
        d = date(2026, 11, 10)
        rows = []
        while d <= date(2026, 12, 18):
            rows.append(("IB", d.isoformat(), 1 if d.weekday() < 5 else 0))
            d += timedelta(days=1)
        db.executemany(
            "INSERT OR IGNORE INTO market_calendar(market, trade_date, is_open) VALUES (?, ?, ?)",
            rows,
        )
        db.commit()
    return dst


@pytest.mark.parametrize("retry_commit", [False, True])
def test_r01_r02_production_29day_2680027_uses_single_workbook_two_batches(tmp_path, monkeypatch, retry_commit):
    """R01/R02: Real HTTP /estimate -> /plans -> /start -> WindBatchSession (1 open, 1 control, 2 batches 60+56, 0 legacy)."""
    work_db = _prep_db(tmp_path)
    with closing(open_connection(work_db)) as db:
        open_days = [
            r[0] for r in db.execute(
                "SELECT trade_date FROM market_calendar WHERE market='IB' AND is_open=1 "
                "AND trade_date BETWEEN '2026-11-10' AND '2026-12-18' ORDER BY trade_date"
            ).fetchall()
        ]
    assert len(open_days) == 29

    # Track low-level Excel script calls & legacy driver calls.
    opens = closes = controls = legacy_calls = 0
    workbook_sheet_ids: list[str] = []
    actual_batches: list[list[tuple[str, str, str]]] = []

    from backend.app.providers import wind_mac, wind_provider

    def _forbid_legacy(*args, **kwargs):
        nonlocal legacy_calls
        legacy_calls += 1
        raise AssertionError("LEGACY_PER_METRIC_DRIVER_CALLED")

    monkeypatch.setattr(wind_mac.MacOsAppleScriptWindDriver, "fetch_interbank_daily", _forbid_legacy)
    monkeypatch.setattr(wind_mac.MacOsAppleScriptWindDriver, "fetch_historical_outstanding", _forbid_legacy)
    monkeypatch.setattr(wind_provider.WindProvider, "check_health",
                        lambda self: wind_mac.ProviderHealth(available=True, driver="mac_applescript", detail="ok"))
    monkeypatch.setattr(wind_provider, "_excel_installation", lambda: (True, "/Applications/Microsoft Excel.app", ["16.110.3"]))
    monkeypatch.setattr(wind_provider, "_wind_addin_present", lambda: True)

    def _fake_run_script(self, script: str, *args: str, timeout: int = 240) -> str:
        nonlocal opens, closes, controls
        if "make new workbook" in script:
            opens += 1
            return "BO_WB_1.xlsx"
        if "close w saving no" in script:
            closes += 1
            return "CLOSED"
        workbook_sheet_ids.append((args[0], args[1]))
        batch_id, rows_tsv, formulas_text = args[2], args[3], args[4]
        if batch_id.endswith("-ctrl"):
            controls += 1
            return script_snapshot(args, f"BATCH::{batch_id}\n232480007.IB\t2026-10-30\t106.9026\t46000\t491751960\t__BLANK__")
        # Parse actual written formulas from formulas_text + rows_tsv!
        row_keys = [tuple(line.split("\t")) for line in rows_tsv.splitlines() if line.strip()]
        col_to_metric = {"C": "avg_price", "D": "face_volume", "E": "amount", "F": "balance"}
        batch_keys: list[tuple[str, str, str]] = []
        for f_line in formulas_text.splitlines():
            if not f_line.strip():
                continue
            addr, _formula = f_line.split("::", 1)
            col = addr[0]
            r_idx = int(addr[1:]) - 2
            code, day = row_keys[r_idx]
            batch_keys.append((code, day, col_to_metric[col]))
        actual_batches.append(batch_keys)
        out = [f"BATCH::{batch_id}"]
        for code, day in row_keys:
            out.append(f"{code}\t{day}\t105.8019\t8160\t86334350\t300")
        return script_snapshot(args, "\n".join(out))

    monkeypatch.setattr(wind_mac.WindBatchSession, "_run_script", _fake_run_script)

    # Stub DM provider at the network boundary to return valuations for the 29 days.
    class _FakeDM:
        def fetch(self, query):
            b = NormalizedBatch()
            for day in open_days:
                if query["start"] <= day <= query["end"]:
                    b.dm_valuations.append({
                        "bond_code": query["bondCode"], "trade_date": day, "clean_price": 100.1,
                        "ytm_pct": 2.1, "yte_pct": 2.0, "tenor_years": 3.0,
                        "tenor_source": "DM", "valuation_source": "DM", "source_json": "{}", "imported_at": "t",
                    })
            b.valuation_evidence = {"trades_complete": True, "windows": [{"start": query["start"], "end": query["end"], "complete": True}]}
            return b

        def close(self):
            pass

    bond = {
        "bond_code": "2680027.IB", "short_name": "26首发债02", "issuer": "北京首都开发股份有限公司",
        "market": "IB", "com_uni_code": 1001, "bond_uni_code": 2680027,
        "issue_date": "2026-08-14", "interest_start": "2026-08-17",
        "list_date": "2026-08-19", "maturity_date": "2029-08-17",
        "fundamentals_status": "verified",
    }
    tok = issue_selection_token(import_routes._SELECTION_SECRET, [bond])
    app = create_app(db_path=work_db, local_token="tok")
    app.state.import_runner._provider_factory = lambda *_: _FakeDM()
    headers = {"X-Local-Token": "tok"}

    with TestClient(app) as client:
        est = client.post("/api/import/estimate", json={
            "bond_codes": ["2680027.IB"], "date_start": "2026-11-10", "date_end": "2026-12-18",
            "channel_mode": "DM_WIND", "backfill_wind_gaps": True, "selection_tokens": [tok],
        }, headers=headers)
        assert est.status_code == 200
        est_body = est.json()
        assert est_body["wind_batches_total"] == 2
        assert est_body["wind_formulas_total"] == 116

        created = client.post("/api/import/plans", json={
            "bond_codes": ["2680027.IB"], "date_start": "2026-11-10", "date_end": "2026-12-18",
            "channel_mode": "DM_WIND", "backfill_wind_gaps": True, "selection_tokens": [tok],
            "estimate_fingerprint": est_body["estimate_fingerprint"],
        }, headers=headers).json()
        plan_id = created["plan_id"]
        from backend.app.services import import_engine
        commit = import_engine.commit_bond
        if retry_commit:
            def fail_commit(*args, **kwargs):
                raise sqlite3.OperationalError("local commit interrupted")
            monkeypatch.setattr(import_engine, "commit_bond", fail_commit)
        client.post(f"/api/import/plans/{plan_id}/start", headers=headers)
        if retry_commit:
            assert app.state.import_runner.wait_for_exit(5)
            failed = client.get(f"/api/import/plans/{plan_id}", headers=headers).json()
            assert failed["items"][0]["status"] == "FAILED"
            monkeypatch.setattr(import_engine, "commit_bond", commit)
            monkeypatch.setattr(wind_provider.WindProvider, "check_health", lambda self: wind_mac.ProviderHealth(available=False, driver="mac_applescript", detail="offline"))
            assert client.post(f"/api/import/plans/{plan_id}/retry-failed", headers=headers).status_code == 200
        for _ in range(80):
            cur = client.get(f"/api/import/plans/{plan_id}", headers=headers).json()
            if cur["status"] in ("COMPLETED", "PAUSED_USER", "PAUSED_CAPTCHA", "ABANDONED"):
                break
            time.sleep(0.05)
        assert cur["status"] == "COMPLETED"

    expected = Counter(
        ("2680027.IB", day, field)
        for day in open_days
        for field in ("avg_price", "face_volume", "amount", "balance")
    )
    assert [len(b) for b in actual_batches] == [60, 56]
    assert Counter(k for b in actual_batches for k in b) == expected
    assert (opens, closes, controls, legacy_calls) == (1, 1, 1, 0)
    assert len(set(workbook_sheet_ids)) == 1
    with closing(open_connection(work_db)) as db:
        amounts = db.execute("SELECT trade_date, amount_wan FROM wind_interbank_daily WHERE bond_code='2680027.IB' ORDER BY trade_date").fetchall()
        assert [d for d, _ in amounts] == open_days
        assert all(amount == pytest.approx(8633.435) for _, amount in amounts)
        balances = db.execute("SELECT trade_date,outstanding_wan FROM historical_outstanding WHERE bond_code='2680027.IB' AND is_approx=0 ORDER BY trade_date").fetchall()
        assert [d for d, _ in balances] == open_days
        assert all(amount == 3000000 for _, amount in balances)


def test_r01_r02_control_failures_and_mixed_multi_bond_matrix(tmp_path, monkeypatch):
    """R01/R02: Control rejects blank/zero/wrong; 4-bond mixed gaps pack into 1 batch of 13 formulas; 59+3 splits."""
    from backend.app.providers import wind_mac, wind_provider
    from backend.app.providers.gap_planner import BondGapPlan
    from backend.app.providers.wind_batches import plan_wind_batches
    from backend.app.providers.wind_provider import WindControlError

    # 59 balance + 3 IB on same day -> 2 batches (59 and 3, or <=60); 60 -> 1; 61 -> 2.
    d60 = [(date(2026, 9, 1) + timedelta(days=i)).isoformat() for i in range(60)]
    s59_3 = plan_wind_batches([
        BondGapPlan(bond_code="X.IB", market="IB", action_type="WIND_GAP_ONLY",
                    wind_ib_missing_dates=[d60[59]], wind_out_missing_dates=d60[:60]),
    ], max_formulas=60)
    assert [b.formula_count for b in s59_3.batches] == [59, 4]
    assert all(b.formula_count <= 60 for b in s59_3.batches)
    assert [b.formula_count for b in plan_wind_batches([
        BondGapPlan(bond_code="X.SH", market="SH", action_type="WIND_GAP_ONLY", wind_out_missing_dates=d60)
    ]).batches] == [60]
    d61 = d60 + ["2026-10-31"]
    assert [b.formula_count for b in plan_wind_batches([
        BondGapPlan(bond_code="X.SH", market="SH", action_type="WIND_GAP_ONLY", wind_out_missing_dates=d61)
    ]).batches] == [60, 1]

    # Negative control: blank / all-zero / wrong non-zero must all raise WindControlError.
    monkeypatch.setattr(wind_provider, "_excel_installation", lambda: (True, "/Applications/Microsoft Excel.app", ["16.110.3"]))
    monkeypatch.setattr(wind_provider, "_wind_addin_present", lambda: True)
    for bad_line in (
        "232480007.IB\t2026-10-30\t__BLANK__\t__BLANK__\t__BLANK__\t__BLANK__",
        "232480007.IB\t2026-10-30\t0\t0\t0\t__BLANK__",
        "232480007.IB\t2026-10-30\t100.0\t1000\t1000000\t__BLANK__",
    ):
        def _bad_run(self, script, *args, timeout=240, _bad=bad_line):
            if "make new workbook" in script:
                return "BO_CTRL.xlsx"
            if "close w saving no" in script:
                return "CLOSED"
            return script_snapshot(args, f"BATCH::{args[2]}\n{_bad}")
        monkeypatch.setattr(wind_mac.WindBatchSession, "_run_script", _bad_run)
        wp = wind_provider.WindProvider()
        with pytest.raises(WindControlError):
            wp.open_batch_session("bad-ctrl")

    # 4-bond mixed gaps in one batch (13 formulas total) via production runner.
    work_db = _prep_db(tmp_path, "mixed4.sqlite")
    with closing(open_connection(work_db)) as db:
        db.execute("INSERT OR IGNORE INTO market_calendar(market, trade_date, is_open) VALUES ('SH','2026-11-25',1)")
        for c, m, name in (("A9.IB", "IB", "A9"), ("B9.IB", "IB", "B9"), ("C9.SH", "SH", "C9"), ("D9.IB", "IB", "D9")):
            db.execute("INSERT OR IGNORE INTO bonds(bond_code,short_name,issuer,market,updated_at) VALUES(?,?,?,'" + m + "','t')", (c, name, "发行人"))
        # Pre-fill B9 IB and D9 balance so only their missing slices are scheduled!
        db.execute("INSERT OR IGNORE INTO wind_interbank_daily(bond_code,trade_date,fetch_status,avg_clean_price,face_volume_wan,amount_wan,source_label,imported_at) VALUES('B9.IB','2026-11-25','OK',105.8019,8160,8633.435,'Wind Excel','t')")
        db.execute("INSERT OR IGNORE INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) VALUES('D9.IB','2026-11-25',3000000,0,'Wind Excel','t')")
        db.commit()

    batches_seen = []
    def _mix_run(self, script, *args, timeout=240):
        if "make new workbook" in script:
            return "BO_MIX.xlsx"
        if "close w saving no" in script:
            return "CLOSED"
        bid, rtsv, ftxt = args[2], args[3], args[4]
        if bid.endswith("-ctrl"):
            return script_snapshot(args, f"BATCH::{bid}\n232480007.IB\t2026-10-30\t106.9026\t46000\t491751960\t__BLANK__")
        batches_seen.append([ln for ln in ftxt.splitlines() if ln.strip()])
        out = [f"BATCH::{bid}"]
        for line in rtsv.splitlines():
            c, day = line.split("\t")
            out.append(f"{c}\t{day}\t105.8019\t8160\t86334350\t300")
        return script_snapshot(args, "\n".join(out))

    monkeypatch.setattr(wind_mac.WindBatchSession, "_run_script", _mix_run)
    monkeypatch.setattr(wind_provider.WindProvider, "check_health",
                        lambda self: wind_mac.ProviderHealth(available=True, driver="mac_applescript", detail="ok"))

    class _MixDM:
        def fetch(self, q):
            b = NormalizedBatch()
            for day in ("2026-11-25", "2026-11-26"):
                if q["start"] <= day <= q["end"]:
                    b.dm_valuations.append({
                        "bond_code": q["bondCode"], "trade_date": day, "clean_price": 100.0,
                        "ytm_pct": 2.0, "yte_pct": 2.0, "tenor_years": 2.0,
                        "tenor_source": "DM", "valuation_source": "DM", "source_json": "{}", "imported_at": "t",
                    })
            b.valuation_evidence = {"trades_complete": True, "windows": [{"start": q["start"], "end": q["end"], "complete": True}]}
            return b
        def close(self): pass

    app = create_app(db_path=work_db, local_token="tok")
    app.state.import_runner._provider_factory = lambda *_: _MixDM()
    headers = {"X-Local-Token": "tok"}
    with TestClient(app) as client:
        # 2026-11-25..2026-11-26 for A9 (2d*4=8), 2026-11-25 only for B9 (1), C9 (1), D9 (3) -> 8+1+1+3 = 13 formulas in 1 batch!
        with closing(open_connection(work_db)) as db:
            for c in ("B9.IB", "C9.SH", "D9.IB"):
                db.execute("INSERT OR IGNORE INTO dm_valuations(bond_code,trade_date,clean_price,ytm_pct,yte_pct,imported_at) VALUES(?,'2026-11-26',100,2,2,'t')", (c,))
                db.execute("INSERT OR IGNORE INTO wind_interbank_daily(bond_code,trade_date,fetch_status,avg_clean_price,face_volume_wan,amount_wan,source_label,imported_at) VALUES(?,'2026-11-26','OK',105.8019,8160,8633.435,'Wind Excel','t')", (c,))
                db.execute("INSERT OR IGNORE INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) VALUES(?,'2026-11-26',3000000,0,'Wind Excel','t')", (c,))
            db.commit()
        pid = client.post("/api/import/plans", json={
            "bond_codes": ["A9.IB", "B9.IB", "C9.SH", "D9.IB"],
            "date_start": "2026-11-25", "date_end": "2026-11-26",
            "channel_mode": "DM_WIND", "backfill_wind_gaps": True,
        }, headers=headers).json()["plan_id"]
        client.post(f"/api/import/plans/{pid}/start", headers=headers)
        for _ in range(60):
            cur = client.get(f"/api/import/plans/{pid}", headers=headers).json()
            if cur["status"] == "COMPLETED":
                break
            time.sleep(0.05)
        assert cur["status"] == "COMPLETED"
    assert len(batches_seen) == 1
    assert len(batches_seen[0]) == 13


@pytest.mark.parametrize("missing_staged_balance", [False, "missing", "wrong_value"])
def test_r03_r04_dm_wind_pause_on_batch2_persists_staging_and_restarts_remaining_152_formulas(tmp_path, monkeypatch, missing_staged_balance):
    """R03/R04: 68-day DM_WIND pauses on batch 2 -> 0 batch 3 calls -> restart resumes ONLY batches 3..5 (152 formulas)."""
    import threading
    from backend.app.providers import wind_mac, wind_provider

    work_db = _prep_db(tmp_path, "r03_68.sqlite")
    with closing(open_connection(work_db)) as db:
        d = date(2026, 8, 19)
        cal_rows = []
        for _ in range(120):
            is_open = 1 if d.weekday() < 5 else 0
            cal_rows.append(("IB", d.isoformat(), is_open))
            d += timedelta(days=1)
        db.executemany("INSERT OR IGNORE INTO market_calendar(market, trade_date, is_open) VALUES (?, ?, ?)", cal_rows)
        db.commit()
        open_68 = [
            r["trade_date"]
            for r in db.execute(
                "SELECT trade_date FROM market_calendar WHERE market='IB' AND is_open=1 AND trade_date >= '2026-08-19' ORDER BY trade_date LIMIT 68"
            ).fetchall()
        ]

    batch2_entered = threading.Event()
    release_batch2 = threading.Event()
    seg1_batches: list[int] = []
    seg2_batches: list[int] = []
    current_seg = [1]
    closes = [0]

    monkeypatch.setattr(wind_provider, "_excel_installation", lambda: (True, "/Applications/Microsoft Excel.app", ["16.110.3"]))
    monkeypatch.setattr(wind_provider, "_wind_addin_present", lambda: True)
    monkeypatch.setattr(wind_provider.WindProvider, "check_health",
                        lambda self: wind_mac.ProviderHealth(available=True, driver="mac_applescript", detail="ok"))

    def _run_68(self, script, *args, timeout=240):
        if "make new workbook" in script:
            return "BO_68.xlsx"
        if "close w saving no" in script:
            closes[0] += 1
            return "CLOSED"
        bid, rtsv, ftxt = args[2], args[3], args[4]
        if bid.endswith("-ctrl"):
            return script_snapshot(args, f"BATCH::{bid}\n232480007.IB\t2026-10-30\t106.9026\t46000\t491751960\t__BLANK__")
        f_count = len([ln for ln in ftxt.splitlines() if ln.strip()])
        if current_seg[0] == 1:
            seg1_batches.append(f_count)
            if len(seg1_batches) == 2:
                batch2_entered.set()
                release_batch2.wait(timeout=5.0)
        else:
            seg2_batches.append(f_count)
        out = [f"BATCH::{bid}"]
        for line in rtsv.splitlines():
            c, day = line.split("\t")
            out.append(f"{c}\t{day}\t105.8019\t8160\t86334350\t300")
        return script_snapshot(args, "\n".join(out))

    monkeypatch.setattr(wind_mac.WindBatchSession, "_run_script", _run_68)

    class _DM68:
        def fetch(self, q):
            b = NormalizedBatch()
            for day in open_68:
                if q["start"] <= day <= q["end"]:
                    b.dm_valuations.append({
                        "bond_code": q["bondCode"], "trade_date": day, "clean_price": 100.0,
                        "ytm_pct": 2.0, "yte_pct": 2.0, "tenor_years": 2.0,
                        "tenor_source": "DM", "valuation_source": "DM", "source_json": "{}", "imported_at": "t",
                    })
            b.valuation_evidence = {"trades_complete": True, "windows": [{"start": q["start"], "end": q["end"], "complete": True}]}
            return b
        def close(self): pass

    bond = {
        "bond_code": "2680027.IB", "short_name": "26首发债02", "issuer": "首开",
        "market": "IB", "com_uni_code": 1001, "bond_uni_code": 2680027,
        "issue_date": "2026-08-14", "interest_start": "2026-08-17",
        "list_date": "2026-08-19", "maturity_date": "2029-08-17", "fundamentals_status": "verified",
    }
    tok = issue_selection_token(import_routes._SELECTION_SECRET, [bond])
    headers = {"X-Local-Token": "tok"}

    # Segment 1: pause during batch 2.
    app1 = create_app(db_path=work_db, local_token="tok")
    app1.state.import_runner._provider_factory = lambda *_: _DM68()
    with TestClient(app1) as client1:
        pid = client1.post("/api/import/plans", json={
            "bond_codes": ["2680027.IB"], "date_start": open_68[0], "date_end": open_68[-1],
            "channel_mode": "DM_WIND", "backfill_wind_gaps": True, "selection_tokens": [tok],
        }, headers=headers).json()["plan_id"]
        client1.post(f"/api/import/plans/{pid}/start", headers=headers)
        assert batch2_entered.wait(timeout=5.0)
        snap = client1.get(f"/api/import/plans/{pid}", headers=headers).json()
        assert snap["progress"]["current_batch"] == 2
        assert snap["progress"]["total_batches"] == 5
        import json
        for snapshot in [snap, client1.get("/api/import/plans/active", headers=headers).json()]:
            assert "staging" not in json.loads(snapshot["items"][0]["checkpoint_json"])
        client1.post(f"/api/import/plans/{pid}/pause", headers=headers)
        release_batch2.set()
        assert app1.state.import_runner.wait_for_exit(timeout=5.0)

    assert seg1_batches == [60, 60]
    assert closes[0] == 1
    with closing(open_connection(work_db)) as db:
        assert db.execute("SELECT count(*) FROM wind_interbank_daily WHERE bond_code='2680027.IB'").fetchone()[0] == 0

        if missing_staged_balance:
            cp = json.loads(db.execute("SELECT checkpoint_json FROM import_plan_items WHERE plan_id=?", (pid,)).fetchone()[0])
            balances = cp["staging"]["wind_rows"]["balance"]
            if missing_staged_balance == "missing":
                del balances[open_68[0]]
            else:
                balances[open_68[0]]["outstanding_wan"] = 300
            db.execute("UPDATE import_plan_items SET checkpoint_json=? WHERE plan_id=?", (json.dumps(cp), pid))
            db.commit()

    # Segment 2: brand-new app instance (simulating process restart) resumes ONLY batches 3..5 (152 formulas)!
    current_seg[0] = 2
    app2 = create_app(db_path=work_db, local_token="tok")
    app2.state.import_runner._provider_factory = lambda *_: _DM68()
    with TestClient(app2) as client2:
        client2.post(f"/api/import/plans/{pid}/resume", headers=headers)
        for _ in range(80):
            cur = client2.get(f"/api/import/plans/{pid}", headers=headers).json()
            if cur["status"] == "COMPLETED":
                break
            time.sleep(0.05)
        assert cur["status"] == "COMPLETED"

    if missing_staged_balance:
        assert seg2_batches == [57, 60, 36]
        assert sum(seg2_batches) == 153
    else:
        assert seg2_batches == [60, 60, 32]
        assert sum(seg2_batches) == 152
    with closing(open_connection(work_db)) as db:
        assert db.execute("SELECT count(*) FROM wind_interbank_daily WHERE bond_code='2680027.IB'").fetchone()[0] == 68
        assert db.execute("SELECT count(*) FROM historical_outstanding WHERE bond_code='2680027.IB' AND is_approx=0").fetchone()[0] == 68
        assert db.execute("SELECT min(outstanding_wan) FROM historical_outstanding WHERE bond_code='2680027.IB'").fetchone()[0] == 3000000


@pytest.mark.parametrize("pause_during_open", [True, False])
def test_r01_control_failure_never_falls_back_to_legacy_driver(tmp_path, monkeypatch, pause_during_open):
    """R01: If batch session / control fails, ImportRunner must NOT fall back to legacy per-metric fetch."""
    from backend.app.providers import wind_mac, wind_provider

    work_db = _prep_db(tmp_path, "r01_nofb.sqlite")
    legacy_calls = [0]
    monkeypatch.setattr(wind_provider, "_excel_installation", lambda: (True, "/Applications/Microsoft Excel.app", ["16.110.3"]))
    monkeypatch.setattr(wind_provider, "_wind_addin_present", lambda: True)
    monkeypatch.setattr(wind_provider.WindProvider, "check_health",
                        lambda self: wind_mac.ProviderHealth(available=True, driver="mac_applescript", detail="ok"))
    monkeypatch.setattr(wind_provider.WindProvider, "fetch",
                        lambda self, q: legacy_calls.__setitem__(0, legacy_calls[0] + 1))

    control_calls = []
    def _bad_ctrl(self, script, *args, timeout=240):
        if "make new workbook" in script:
            if pause_during_open:
                with closing(open_connection(work_db)) as db:
                    from backend.app.services import import_engine
                    import_engine.pause_plan(db, pid)
            return "BO_BAD.xlsx"
        if "close w saving no" in script:
            return "CLOSED"
        control_calls.append(args[2])
        return script_snapshot(args, f"BATCH::{args[2]}\n232480007.IB\t2026-10-30\t100.0\t1000\t1000000\t__BLANK__")

    monkeypatch.setattr(wind_mac.WindBatchSession, "_run_script", _bad_ctrl)

    class _DMOk:
        def fetch(self, q):
            b = NormalizedBatch()
            b.dm_valuations.append({
                "bond_code": q["bondCode"], "trade_date": "2026-11-25", "clean_price": 100.0,
                "ytm_pct": 2.0, "yte_pct": 2.0, "tenor_years": 2.0,
                "tenor_source": "DM", "valuation_source": "DM", "source_json": "{}", "imported_at": "t",
            })
            b.valuation_evidence = {"trades_complete": True, "windows": [{"start": q["start"], "end": q["end"], "complete": True}]}
            return b
        def close(self): pass

    bond = {
        "bond_code": "2680027.IB", "short_name": "26首发债02", "issuer": "首开",
        "market": "IB", "com_uni_code": 1001, "bond_uni_code": 2680027,
        "issue_date": "2026-11-24", "interest_start": "2026-11-25",
        "list_date": "2026-11-25", "maturity_date": "2029-11-25", "fundamentals_status": "verified",
    }
    tok = issue_selection_token(import_routes._SELECTION_SECRET, [bond])
    app = create_app(db_path=work_db, local_token="tok")
    app.state.import_runner._provider_factory = lambda *_: _DMOk()
    headers = {"X-Local-Token": "tok"}
    with TestClient(app) as client:
        pid = client.post("/api/import/plans", json={
            "bond_codes": ["2680027.IB"], "date_start": "2026-11-25", "date_end": "2026-11-25",
            "channel_mode": "DM_WIND", "backfill_wind_gaps": True, "selection_tokens": [tok],
        }, headers=headers).json()["plan_id"]
        client.post(f"/api/import/plans/{pid}/start", headers=headers)
        assert app.state.import_runner.wait_for_exit(timeout=5.0)
        cur = client.get(f"/api/import/plans/{pid}", headers=headers).json()
        assert legacy_calls[0] == 0
        assert len(control_calls) == (0 if pause_during_open else 1)
        assert cur["status"] == "PAUSED_USER"
        assert cur["items"][0]["status"] in ("PENDING", "FAILED")


