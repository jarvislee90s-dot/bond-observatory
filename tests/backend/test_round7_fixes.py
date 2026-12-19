"""Round 7 regression tests covering P1-1, P1-2, P1-3, and hardening fixes."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend.app.paths import resolve_resource_path


@pytest.fixture()
def work_db(tmp_path: Path) -> Path:
    dst = tmp_path / "work.sqlite"
    shutil.copyfile(resolve_resource_path("golden_observatory.sqlite"), dst)
    return dst


def test_p1_1_real_dm_transform_callable_partial_valuation_backfill(work_db):
    """P1-1: Real DMProvider.transform_data -> apply_batch -> gap_planner -> backfill YTE."""
    from backend.app.db.connection import open_connection
    from backend.app.providers.dm_provider import DMProvider
    from backend.app.providers.gap_planner import compute_bond_gap
    from backend.app.services import import_engine

    code = "232480007.IB"
    with sqlite3.connect(work_db) as db:
        db.execute("UPDATE bonds SET callable_flag=1, perpetual_flag=0 WHERE bond_code=?", (code,))
        db.execute("DELETE FROM dm_valuations WHERE bond_code=? AND trade_date='2026-11-25'", (code,))
        bond_row = db.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone()
        cols = [d[0] for d in db.execute("SELECT * FROM bonds LIMIT 0").description]
        bond_meta = dict(zip(cols, bond_row))
        db.commit()

    provider = DMProvider()
    # First fetch: DM returns ONLY valuationType=1 (YTM=2.50%), no YTE row at all.
    raw_first = {
        "target": {"bondCode": code, "name": bond_meta["short_name"], "issuer": bond_meta["issuer"],
                   "comUniCode": 1001, "bondUniCode": 2001},
        "valuations": [
            {"id": 101, "valuationDate": "2026-11-25", "valuationType": 1,
             "valuationYield": 2.50, "valuationNetPrice": 100.12,
             "remainingTenorYear": 3.5, "reliabilityType": 1},
        ],
        "trades": [],
        "exchange_daily": [],
        "valuation_windows": [{"start": "2026-11-25", "end": "2026-11-25", "complete": True}],
        "trades_complete": True,
    }
    batch1 = provider.transform_data(raw_first, {"codes": [code]})
    with closing(open_connection(work_db)) as db:
        import_engine.apply_batch(db, batch1)
        db.commit()
        gap = compute_bond_gap(db, bond_meta, "2026-11-25", "2026-11-25", "DM_ONLY", False)
        assert "2026-11-25" in gap.dm_missing_dates

    # Second fetch: DM now publishes valuationType=2 (YTE=2.15%) alongside YTM=2.50%.
    raw_second = {
        "target": {"bondCode": code, "name": bond_meta["short_name"], "issuer": bond_meta["issuer"],
                   "comUniCode": 1001, "bondUniCode": 2001},
        "valuations": [
            {"id": 101, "valuationDate": "2026-11-25", "valuationType": 1,
             "valuationYield": 2.50, "valuationNetPrice": 100.12,
             "remainingTenorYear": 3.5, "reliabilityType": 1},
            {"id": 102, "valuationDate": "2026-11-25", "valuationType": 2,
             "valuationYield": 2.15, "valuationNetPrice": 100.12,
             "remainingTenorYear": 1.5, "reliabilityType": 1},
        ],
        "trades": [],
        "exchange_daily": [],
        "valuation_windows": [{"start": "2026-11-25", "end": "2026-11-25", "complete": True}],
        "trades_complete": True,
    }
    batch2 = provider.transform_data(raw_second, {"codes": [code]})
    with closing(open_connection(work_db)) as db:
        import_engine.apply_batch(db, batch2)
        db.commit()
        row = db.execute(
            "SELECT ytm_pct, yte_pct FROM dm_valuations WHERE bond_code=? AND trade_date='2026-11-25'",
            (code,),
        ).fetchone()
        assert float(row[0]) == pytest.approx(2.50)
        assert float(row[1]) == pytest.approx(2.15)
        gap2 = compute_bond_gap(db, bond_meta, "2026-11-25", "2026-11-25", "DM_ONLY", False)
        assert gap2.dm_missing_dates == []


def test_p1_2_review_persists_past_20_checkpoints_and_requires_trades_complete(work_db):
    """P1-2: Unresolved review dates survive >20 newer checkpoints, and valuation alone cannot clear."""
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch
    from backend.app.providers.gap_planner import compute_bond_gap
    from backend.app.services.import_runner import ImportRunner

    code = "232480007.IB"
    with sqlite3.connect(work_db) as db:
        db.execute(
            "INSERT INTO import_plans(plan_id,status,channel_mode,backfill_wind_gaps,date_start,date_end,"
            "total_bonds,completed_bonds,failed_bonds,created_at,updated_at) "
            "VALUES('p-old','COMPLETED','DM_ONLY',0,'2026-11-25','2026-11-25',1,1,0,'2026-12-01T00:00:00Z','2026-12-01T00:00:00Z')"
        )
        db.execute(
            "INSERT INTO import_plan_items(plan_id,bond_code,action_type,status,checkpoint_json,updated_at) "
            "VALUES('p-old',?,'INCREMENTAL','FAILED',?,?)",
            (code, json.dumps({"pagination_interrupted_dates": ["2026-11-25"]}), "2026-12-01T00:00:00Z"),
        )
        for i in range(25):
            pid = f"p-newer-{i}"
            ts = f"2026-12-02T00:{i:02d}:00Z"
            db.execute(
                "INSERT INTO import_plans(plan_id,status,channel_mode,backfill_wind_gaps,date_start,date_end,"
                "total_bonds,completed_bonds,failed_bonds,created_at,updated_at) "
                "VALUES(?,'COMPLETED','DM_ONLY',0,'2026-11-26','2026-11-26',1,1,0,?,?)",
                (pid, ts, ts),
            )
            db.execute(
                "INSERT INTO import_plan_items(plan_id,bond_code,action_type,status,checkpoint_json,updated_at) "
                "VALUES(?,?,'SKIP','DONE','{}',?)",
                (pid, code, ts),
            )
        bond_row = db.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone()
        cols = [d[0] for d in db.execute("SELECT * FROM bonds LIMIT 0").description]
        bond_meta = dict(zip(cols, bond_row))
        db.commit()

    with closing(open_connection(work_db)) as db:
        gap = compute_bond_gap(db, bond_meta, "2026-11-25", "2026-11-26", "DM_ONLY", False)
        assert "2026-11-25" in gap.dm_review_dates

    # Now test that when 2026-11-25 is BOTH missing valuation AND flagged for review,
    # returning valuation WITHOUT trades_complete fails with INCOMPLETE_DM_TRADES_FOR_REVIEW.
    with sqlite3.connect(work_db) as db:
        db.execute("DELETE FROM dm_valuations WHERE bond_code=? AND trade_date='2026-11-25'", (code,))
        db.execute(
            "INSERT INTO import_plans(plan_id,status,channel_mode,backfill_wind_gaps,date_start,date_end,"
            "total_bonds,completed_bonds,failed_bonds,created_at,updated_at) "
            "VALUES('p-run','RUNNING','DM_ONLY',0,'2026-11-25','2026-11-25',1,0,0,'2026-12-03T00:00:00Z','2026-12-03T00:00:00Z')"
        )
        db.execute(
            "INSERT INTO import_plan_items(plan_id,bond_code,action_type,status,checkpoint_json,updated_at) "
            "VALUES('p-run',?,'INCREMENTAL','PENDING','{}','2026-12-03T00:00:00Z')",
            (code,),
        )
        db.commit()

    class _ValOnlyProvider:
        def fetch(self, query):
            b = NormalizedBatch()
            b.dm_valuations.append({
                "bond_code": code, "trade_date": "2026-11-25", "clean_price": 100.0,
                "ytm_pct": 2.5, "yte_pct": None, "tenor_years": 3.0,
                "tenor_source": "DM", "valuation_source": "DM", "source_json": "{}", "imported_at": "t",
            })
            b.valuation_evidence = {"trades_complete": False, "windows": [{"start": "2026-11-25", "end": "2026-11-25", "complete": True}]}
            return b

    runner = ImportRunner(work_db, provider_factory=lambda *_: _ValOnlyProvider())
    with closing(open_connection(work_db)) as db:
        plan = db.execute("SELECT * FROM import_plans WHERE plan_id='p-run'").fetchone()
        item = db.execute("SELECT * FROM import_plan_items WHERE plan_id='p-run'").fetchone()
        p_cols = [d[0] for d in db.execute("SELECT * FROM import_plans LIMIT 0").description]
        i_cols = [d[0] for d in db.execute("SELECT * FROM import_plan_items LIMIT 0").description]
        runner._execute_bond(dict(zip(p_cols, plan)), dict(zip(i_cols, item)), _ValOnlyProvider(), None)
    with sqlite3.connect(work_db) as db:
        st, err = db.execute(
            "SELECT status, error_message FROM import_plan_items WHERE plan_id='p-run' AND bond_code=?",
            (code,),
        ).fetchone()
        val_count = db.execute(
            "SELECT COUNT(*) FROM dm_valuations WHERE bond_code=? AND trade_date='2026-11-25'",
            (code,),
        ).fetchone()[0]
        assert st == "FAILED"
        assert err == "RuntimeError"
        assert val_count == 0


def test_p1_3_ordinary_package_scale_row_pending_and_clean_selection_export(work_db, tmp_path):
    """P1-3: Scale rows in ordinary packages become 待核; clean selection export stays exact."""
    from backend.app.services import balance_units, package_io

    # 1. Clean selection export from a DB that also contains 待核 rows in another bond.
    clean_code = "232480007.IB"
    dirty_code = "232680045.IB"
    with sqlite3.connect(work_db) as db:
        db.execute("DELETE FROM historical_outstanding")
        db.execute(
            "INSERT INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) "
            "VALUES(?,'2026-12-20',3000000.0,0,'Wind Excel','2026-12-20T00:00:00Z')",
            (clean_code,),
        )
        db.execute(
            "INSERT INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) "
            "VALUES(?,'2026-12-20',150.0,0,'待核：未知','2026-12-20T00:00:00Z')",
            (dirty_code,),
        )
        db.commit()

    clean_pkg = tmp_path / "clean_only.sqlite"
    package_io.export_package(work_db, "sqlite", [clean_code], False, clean_pkg)
    with sqlite3.connect(clean_pkg) as pkg_db:
        uv = pkg_db.execute("SELECT value FROM schema_meta WHERE key=?", (balance_units.UNIT_KEY,)).fetchone()[0]
        assert uv == balance_units.UNIT_WAN

    target_db = tmp_path / "target.sqlite"
    shutil.copyfile(resolve_resource_path("golden_observatory.sqlite"), target_db)
    with sqlite3.connect(target_db) as db:
        db.execute("DELETE FROM historical_outstanding WHERE bond_code=?", (clean_code,))
        db.commit()
    prev1 = package_io.preview_package(target_db, clean_pkg, "sqlite")
    package_io.commit_package(target_db, prev1["preview_token"])
    with sqlite3.connect(target_db) as db:
        lbl = db.execute(
            "SELECT source_label FROM historical_outstanding WHERE bond_code=? AND trade_date='2026-12-20'",
            (clean_code,),
        ).fetchone()[0]
        assert not lbl.startswith(balance_units.PENDING_PREFIX)

    # 2. Package containing a legacy scale row imported into a clean DB -> must get 待核： prefix.
    legacy_pkg = tmp_path / "legacy_scale.sqlite"
    shutil.copyfile(resolve_resource_path("golden_observatory.sqlite"), legacy_pkg)
    with sqlite3.connect(legacy_pkg) as db:
        db.execute("DROP TABLE IF EXISTS import_plan_items")
        db.execute("DROP TABLE IF EXISTS import_plans")
        db.execute("DELETE FROM schema_meta")
        db.executemany("INSERT INTO schema_meta VALUES(?,?,?)", [
            ("package_format", "bond_observatory_pkg", "2026-12-20T00:00:00Z"),
            ("schema_version", "2", "2026-12-20T00:00:00Z"),
            (balance_units.UNIT_KEY, balance_units.UNIT_LEGACY, "2026-12-20T00:00:00Z"),
        ])
        db.execute("DELETE FROM historical_outstanding")
        db.execute(
            "INSERT INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) "
            "VALUES(?,'2026-11-25',300.0,0,'Wind','2026-12-06T00:00:00Z')",
            (clean_code,),
        )
        db.commit()

    target_db2 = tmp_path / "target2.sqlite"
    shutil.copyfile(resolve_resource_path("golden_observatory.sqlite"), target_db2)
    with sqlite3.connect(target_db2) as db:
        db.execute("DELETE FROM historical_outstanding WHERE bond_code=?", (clean_code,))
        balance_units.write_meta(db, balance_units.UNIT_KEY, balance_units.UNIT_WAN)
        db.commit()
    prev2 = package_io.preview_package(target_db2, legacy_pkg, "sqlite")
    package_io.commit_package(target_db2, prev2["preview_token"])
    with sqlite3.connect(target_db2) as db:
        lbl = db.execute(
            "SELECT source_label FROM historical_outstanding WHERE bond_code=? AND trade_date='2026-11-25'",
            (clean_code,),
        ).fetchone()[0]
        assert lbl.startswith(balance_units.PENDING_PREFIX)


def test_hardening_multi_batch_token_conflict(work_db):
    from backend.app.main import create_app
    from backend.app.routers import import_routes
    from backend.app.services.selection_token import issue_selection_token

    t1 = issue_selection_token(import_routes._SELECTION_SECRET, [{
        "bond_code": "999001.IB", "short_name": "测试债", "issuer": "发行人A",
        "market": "IB", "com_uni_code": 111, "bond_uni_code": 222,
    }])
    t2 = issue_selection_token(import_routes._SELECTION_SECRET, [{
        "bond_code": "999001.IB", "short_name": "测试债", "issuer": "发行人B",
        "market": "IB", "com_uni_code": 999, "bond_uni_code": 222,
    }])
    app = create_app(db_path=work_db, local_token="tok")
    with TestClient(app) as client:
        resp = client.post("/api/import/estimate", json={
            "bond_codes": ["999001.IB"], "date_start": "2026-11-25", "date_end": "2026-11-25",
            "channel_mode": "DM_ONLY", "selection_tokens": [t1, t2],
        }, headers={"X-Local-Token": "tok"})
        assert resp.status_code == 409
        assert resp.json()["detail"]["code"] == "IDENTITY_CONFLICT_COM_UNI_CODE"


def test_hardening_matured_bond_status_without_tenor_retained():
    from backend.app.providers.issuer_pool import search_issuer_bonds_formal

    raw_rows = [{
        "bondCode": "123456.IB",
        "bondShortName": "已到期测试债",
        "comFullName": "测试发行人",
        "comUniCode": 10258680,
        "bondUniCode": 888888,
        "remainingTenor": None,
        "maturityDate": None,
    }]

    class _Client:
        def post(self, path, body):
            return {"list": raw_rows, "total": 1, "pages": 1, "pageNum": 1}

        def close(self):
            pass

    class _Provider:
        def _client(self):
            return _Client()

    filtered = search_issuer_bonds_formal(
        _Provider(),
        "测试发行人",
        10258680,
        filters={"status": "matured", "tenor_min": None, "tenor_max": None, "refresh": True},
    )
    assert len(filtered["items"]) == 1
    assert filtered["items"][0]["bond_code"] == "123456.IB"


def test_hardening_runner_stop_prevents_new_dispatch(work_db):
    from backend.app.services.import_runner import ImportRunner

    runner = ImportRunner(work_db)
    runner.stop()
    res = runner.dispatch("some-plan-id")
    assert res["accepted"] is False
    assert res["reason"] == "EXITING"
