"""Round-6 counter-example tests and regressions (A through E)."""
from __future__ import annotations

import json
import shutil
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def work_db(tmp_path):
    target = tmp_path / "work.sqlite"
    shutil.copy2(ROOT / "backend" / "resources" / "golden_observatory.sqlite", target)
    return target


def _session():
    return {
        "cookies": {"device_id": "u"},
        "device_id": "u",
        "v": "1",
        "qIntl": "0",
        "brokerPermissionSet": [],
    }


# --------------------------------------------------------------------------- A
def test_a2_a4_issuer_detail_disables_cross_market_dedup_and_aligns_bond_status():
    from backend.app.providers.dm_provider import DMProvider
    from backend.app.services import issuer_snapshot

    issuer_snapshot.clear_issuer_snapshot_cache()
    seen_bodies = []
    rows = [
        {"bondCode": "2280167.IB", "bondUniCode": 101, "bondShortName": "22成华01",
         "comUniCode": 10258680, "comFullName": "成都成华国资经营投资有限责任公司",
         "remainingTenor": "2.00Y", "issueScale": "10", "cbYte": "--", "cbYtm": "2.10"},
        {"bondCode": "184323.SH", "bondUniCode": 102, "bondShortName": "22成华01",
         "comUniCode": 10258680, "comFullName": "成都成华国资经营投资有限责任公司",
         "remainingTenor": "2.00Y", "issueScale": "10", "cbYte": "--", "cbYtm": "2.12"},
    ]

    def handler(request):
        body = json.loads(request.content)
        seen_bodies.append(body)
        return httpx.Response(200, json={"code": 0, "message": "success", "data": {
            "pageNum": 1, "pageSize": 200, "pages": 1, "total": len(rows),
            "hasNextPage": False, "hasPreviousPage": False, "list": rows,
        }})

    provider = DMProvider(session=_session(), transport=httpx.MockTransport(handler))
    res = provider.search_issuer_bonds("成都成华国资经营投资有限责任公司", 10258680)
    assert seen_bodies[0]["crossMarketDedupStatus"] == 0
    assert seen_bodies[0]["bondStatus"] == [17]
    assert {item["bond_code"] for item in res["items"]} == {"2280167.IB", "184323.SH"}


def test_a5_existing_bond_identity_conflict_zero_writes(work_db):
    from backend.app.main import create_app
    from backend.app.providers.base import NormalizedBatch
    from backend.app.providers.dm_provider import DMProvider
    from backend.app.routers import import_routes
    from backend.app.services.selection_token import issue_selection_token

    code = "232680045.IB"
    with sqlite3.connect(work_db) as db:
        before_val = db.execute("SELECT count(*) FROM dm_valuations WHERE bond_code=?", (code,)).fetchone()[0]

    app = create_app(db_path=work_db, local_token="tok")
    headers = {"X-Local-Token": "tok"}
    # Confirm identity with com_uni_code=10258680, bond_uni_code=999888 for an EXISTING bond.
    token = issue_selection_token(import_routes._SELECTION_SECRET, [{
        "bond_code": code, "short_name": "23建发", "issuer": "建发", "market": "IB",
        "com_uni_code": 10258680, "bond_uni_code": 999888,
    }])

    with TestClient(app) as client:
        est = client.post("/api/import/estimate", json={
            "bond_codes": [code], "date_start": "2026-12-01", "date_end": "2026-12-02",
            "channel_mode": "DM_ONLY", "selection_tokens": [token],
        }, headers=headers)
        assert est.status_code == 200
        fp = est.json()["estimate_fingerprint"]
        created = client.post("/api/import/plans", json={
            "bond_codes": [code], "date_start": "2026-12-01", "date_end": "2026-12-02",
            "channel_mode": "DM_ONLY", "selection_tokens": [token], "estimate_fingerprint": fp,
        }, headers=headers)
        assert created.status_code == 200
        plan_id = created.json()["plan_id"]

    # Now execute with a DMProvider that returns a DIFFERENT bondUniCode (111222 != 999888).
    class ConflictProvider(DMProvider):
        def extract_raw(self, query):
            return {
                "target": {"kind": "bond", "bondCode": code, "name": "23建发", "issuer": "建发",
                           "comUniCode": 10258680, "bondUniCode": 111222},
                "trades": [],
                "valuations": [{"id": "v1", "valuationDate": "2026-12-01", "valuationType": 1,
                                "reliabilityType": 1, "valuationYield": "2.0",
                                "valuationNetPrice": "100.0", "remainingTenorYear": "2.0"}],
                "valuation_windows": [{"start": "2026-12-01", "end": "2026-12-02", "complete": True}],
                "confirmed_empty_dates": {},
            }

    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner
    from backend.app.db.connection import open_connection
    with closing(open_connection(work_db)) as db:
        import_engine.start_plan(db, plan_id)
    runner = ImportRunner(work_db, provider_factory=lambda p, o: ConflictProvider(channel_mode="DM_ONLY"))
    runner.dispatch(plan_id)
    runner.wait(10)
    with closing(open_connection(work_db)) as db:
        plan = import_engine.get_plan(db, plan_id)
        after_val = db.execute("SELECT count(*) FROM dm_valuations WHERE bond_code=?", (code,)).fetchone()[0]
    assert plan["items"][0]["status"] == "FAILED"
    assert plan["items"][0]["error_message"] == "IDENTITY_CONFLICT_BOND_UNI_CODE"
    assert after_val == before_val


# --------------------------------------------------------------------------- B
def test_b1_missing_valuation_type_never_writes_both_ytm_and_yte():
    from backend.app.providers.dm_provider import DMProvider

    provider = DMProvider(channel_mode="DM_ONLY")
    query = provider.transform_query({"bondCode": "232680045.IB", "start": "2026-12-01", "end": "2026-12-01"})
    raw = {
        "target": {"kind": "bond", "bondCode": "232680045.IB", "name": "X", "issuer": "Y",
                   "comUniCode": 1, "bondUniCode": 1},
        "trades": [],
        "valuations": [{"id": "v1", "valuationDate": "2026-12-01", "valuationType": None,
                        "reliabilityType": 1, "valuationYield": "2.3456",
                        "valuationNetPrice": "100.1", "remainingTenorYear": "3.0"}],
        "valuation_windows": [{"start": "2026-12-01", "end": "2026-12-01", "complete": True}],
        "confirmed_empty_dates": {},
    }
    batch = provider.transform_data(raw, query)
    # Must NOT write the same yield into both ytm_pct and yte_pct!
    for row in batch.dm_valuations:
        assert not (row.get("ytm_pct") is not None and row.get("yte_pct") is not None and row["ytm_pct"] == row["yte_pct"])
    assert "2026-12-01" in batch.valuation_evidence["failed_dates"]


def test_b2_callable_bond_partial_basis_backfill_preserves_existing_value(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch
    from backend.app.providers.gap_planner import compute_bond_gap
    from backend.app.services import import_engine

    code = "232680045.IB"
    day = "2026-12-01"
    with sqlite3.connect(work_db) as db:
        db.execute("UPDATE bonds SET callable_flag=1, perpetual_flag=0 WHERE bond_code=?", (code,))
        db.execute("DELETE FROM dm_valuations WHERE bond_code=? AND trade_date=?", (code, day))
        db.execute(
            "INSERT INTO dm_valuations(bond_code,trade_date,clean_price,ytm_pct,yte_pct,tenor_years,valuation_source,imported_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (code, day, 100.5, 2.50, None, 5.0, "DM 中债独立估值", "2026-12-16T00:00:00Z"),
        )
        db.commit()

    with closing(open_connection(work_db)) as db:
        bond = dict(db.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone())
        gap = compute_bond_gap(db, bond, day, day, "DM_ONLY", False)
        assert day in gap.dm_missing_dates

        # Backfill YTE without overwriting existing valid YTM (2.50) or clean_price (100.5).
        plan = import_engine.create_plan(db, channel_mode="DM_ONLY", backfill_wind_gaps=False,
                                         date_start=day, date_end=day, bonds=[bond])
        import_engine.start_plan(db, plan["plan_id"])
        import_engine.claim_bond(db, plan["plan_id"], code)
        batch = NormalizedBatch(dm_valuations=[{
            "bond_code": code, "trade_date": day, "clean_price": 99.9,
            "ytm_pct": 9.99, "yte_pct": 2.15, "tenor_years": 2.0,
            "tenor_source": "DM 同日平台期限", "valuation_source": "DM 中债独立估值",
            "source_json": json.dumps({"ytm_years": 5.0, "yte_years": 2.0}),
            "imported_at": "2026-12-17T00:00:00Z",
        }])
        import_engine.commit_bond(db, plan["plan_id"], code, batch)
        row = dict(db.execute("SELECT * FROM dm_valuations WHERE bond_code=? AND trade_date=?", (code, day)).fetchone())
        assert row["ytm_pct"] == pytest.approx(2.50)
        assert row["clean_price"] == pytest.approx(100.5)
        assert row["yte_pct"] == pytest.approx(2.15)


def test_b4_trade_pagination_interruption_persists_review_and_clears_after_success(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch
    from backend.app.providers.gap_planner import compute_bond_gap
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner
    from tests.backend.test_import_runner import _wait, _plan
    from workflow.vendor.dm_history_mcp.errors import DmError

    code = "232680045.IB"
    day = "2026-12-02"
    with sqlite3.connect(work_db) as db:
        db.execute("INSERT OR REPLACE INTO dm_valuations(bond_code,trade_date,clean_price,ytm_pct,imported_at) "
                   "VALUES(?,?,?,?,?)", (code, day, 100.2, 1.5, "2026-12-17T00:00:00Z"))
        db.commit()

    # 1. Simulate trade pagination interruption on first run (even if valuation exists).
    class InterruptedTrades:
        driver = "none"
        def fetch(self, params):
            raise DmError("PAGINATION_INCOMPLETE")
        def close(self): pass

    with closing(open_connection(work_db)) as db:
        # Remove valuation momentarily to trigger DM fetch, or test with missing day
        db.execute("DELETE FROM dm_valuations WHERE bond_code=? AND trade_date=?", (code, day))
        db.commit()
        plan = _plan(db, [code], day, day)
        import_engine.start_plan(db, plan["plan_id"])

    runner = ImportRunner(work_db, provider_factory=lambda p, o: InterruptedTrades())
    runner.dispatch(plan["plan_id"])
    runner.wait(10)
    failed = _wait(runner, plan["plan_id"], {"PAUSED_USER"})
    assert failed["items"][0]["status"] == "FAILED"

    # Put valuation back as if valuation succeeded earlier, while review_dates was persisted.
    with sqlite3.connect(work_db) as db:
        db.execute("INSERT OR REPLACE INTO dm_valuations(bond_code,trade_date,clean_price,ytm_pct,imported_at) "
                   "VALUES(?,?,?,?,?)", (code, day, 100.2, 1.5, "2026-12-17T00:00:00Z"))
        db.commit()

    with closing(open_connection(work_db)) as db:
        bond = dict(db.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone())
        gap1 = compute_bond_gap(db, bond, day, day, "DM_ONLY", False)
        assert day in gap1.dm_review_dates
        import_engine.abandon_plan(db, plan["plan_id"])

    # 2. Valuation alone (with trades_complete=False and 0 trades) must NOT clear review_dates!
    class ValOnlyNoTradeComplete:
        driver = "none"
        def fetch(self, params):
            b = NormalizedBatch()
            b.dm_valuations.append({
                "bond_code": code, "trade_date": day, "clean_price": 100.2,
                "ytm_pct": 1.5, "valuation_source": "测试", "imported_at": "t",
            })
            b.valuation_evidence = {"windows": [{"start": day, "end": day, "complete": True}],
                                    "trades_complete": False,
                                    "confirmed_empty_dates": {}, "failed_dates": [], "failed_reasons": {}}
            return b
        def close(self): pass

    with closing(open_connection(work_db)) as db:
        plan2 = _plan(db, [code], day, day)
        import_engine.start_plan(db, plan2["plan_id"])
    r2 = ImportRunner(work_db, provider_factory=lambda p, o: ValOnlyNoTradeComplete())
    r2.dispatch(plan2["plan_id"])
    r2.wait(10)
    res2 = _wait(r2, plan2["plan_id"], {"PAUSED_USER", "COMPLETED"})
    assert res2["items"][0]["status"] == "FAILED"
    with closing(open_connection(work_db)) as db:
        import_engine.abandon_plan(db, plan2["plan_id"])

    # 3. Complete trades collection succeeds and CLEARS the review flag!
    class CompleteTrades:
        driver = "none"
        def fetch(self, params):
            b = NormalizedBatch()
            b.dm_trades.append({
                "dedup_hash": "okhash-1", "bond_code": code, "trade_date": day,
                "trade_time": "10:00:00", "channel": "银行间", "clean_price": 100.2,
                "ytm_pct": 1.5, "yte_pct": None, "display_yield_pct": 1.5,
                "yield_basis": "YTM", "tenor_years": 2.0, "tenor_source": "DM 同日平台期限",
                "seq_in_bucket": 1, "imported_at": "t",
            })
            b.valuation_evidence = {"windows": [{"start": day, "end": day, "complete": True}],
                                    "trades_complete": True,
                                    "confirmed_empty_dates": {}, "failed_dates": [], "failed_reasons": {}}
            return b
        def close(self): pass

    with closing(open_connection(work_db)) as db:
        plan3 = _plan(db, [code], day, day)
        import_engine.start_plan(db, plan3["plan_id"])
    r3 = ImportRunner(work_db, provider_factory=lambda p, o: CompleteTrades())
    r3.dispatch(plan3["plan_id"])
    r3.wait(10)
    res3 = _wait(r3, plan3["plan_id"], {"COMPLETED"})
    assert res3["status"] == "COMPLETED"
    with closing(open_connection(work_db)) as db:
        gap2 = compute_bond_gap(db, bond, day, day, "DM_ONLY", False)
        assert gap2.dm_review_dates == []


# --------------------------------------------------------------------------- C
def test_c1_c2_package_unknown_balance_excluded_from_turnover_and_backfillable_by_wind(tmp_path):
    from backend.app.db.connection import open_connection
    from backend.app.providers.gap_planner import compute_bond_gap
    from backend.app.services import balance_units, observatory_query, package_io

    # Create target DB with known bond & trade, and export a real package with unknown-unit balance.
    target_db = tmp_path / "target.sqlite"
    shutil.copy2(ROOT / "backend" / "resources" / "golden_observatory.sqlite", target_db)
    src_db = tmp_path / "src.sqlite"
    shutil.copy2(ROOT / "backend" / "resources" / "golden_observatory.sqlite", src_db)

    code = "232480007.IB"
    day = "2026-12-03"
    with sqlite3.connect(src_db) as db:
        db.execute("DELETE FROM schema_meta WHERE key=?", (balance_units.UNIT_KEY,))
        db.execute(
            "INSERT OR REPLACE INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) "
            "VALUES(?,?,?,?,?,?)",
            (code, day, 300.0, 0, "未知来源", "2026-12-10T00:00:00Z"),
        )
        db.commit()

    pkg_db = tmp_path / "pkg.sqlite"
    package_io.export_package(src_db, "sqlite", [code], False, pkg_db)
    with sqlite3.connect(pkg_db) as db:
        db.execute("DELETE FROM schema_meta WHERE key=?", (balance_units.UNIT_KEY,))
        db.commit()

    preview = package_io.preview_package(target_db, pkg_db, "sqlite")
    assert preview["unit_version"] == balance_units.UNIT_UNKNOWN
    package_io.commit_package(target_db, preview["preview_token"])

    with closing(open_connection(target_db)) as db:
        row = db.execute(
            "SELECT source_label FROM historical_outstanding WHERE bond_code=? AND trade_date=?",
            (code, day),
        ).fetchone()
        assert row is not None and row[0].startswith(balance_units.PENDING_PREFIX)
        # C1: Must NOT be used as exact denominator in selection quantities.
        sel = observatory_query.get_selection(db, {"ids": [code], "start": day, "end": day})
        q = [x for x in sel["quantities"] if x["date"] == day]
        assert not q or q[0].get("balance") is None
        # C2: gap_planner must NOT treat 待核 balance as exact Wind balance.
        bond = dict(db.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone())
        gap = compute_bond_gap(db, bond, day, day, "DM_WIND", True)
        assert day in gap.wind_out_missing_dates


def test_c3_turnover_period_end_balance_consistent_when_balance_predates_window(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import observatory_query

    code = "232480007.IB"
    with sqlite3.connect(work_db) as db:
        # Put an exact verified balance BEFORE the query window (2026-10-30), and trade inside (2026-11-25).
        db.execute("DELETE FROM historical_outstanding WHERE bond_code=?", (code,))
        db.execute(
            "INSERT INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) "
            "VALUES(?,?,?,?,?,?)",
            (code, "2026-10-30", 3000000.0, 0, "Wind Excel", "2026-12-17T00:00:00Z"),
        )
        db.commit()

    observatory_query.invalidate_basket_cache()
    with closing(open_connection(work_db)) as db:
        res_turnover = observatory_query.query_basket(db, {
            "sort_metric": "turnover", "sort_dir": "desc",
            "sort_start": "2026-11-25", "sort_end": "2026-11-25",
            "page": 1, "page_size": 50,
        })
        item = next(i for i in res_turnover["items"] if i["bondCode"] == code)
        assert item["liquidity"]["turnoverPct"] is not None
        # Verify cached aggregate also populated outstanding_wan for sorting.
        entry = observatory_query._cached_aggregate(db, "2026-11-25", "2026-11-25")
        if entry is not None:
            try:
                agg_row = entry.run("SELECT outstanding_wan FROM temp.basket_agg WHERE bond_code=?", (code,))
                assert agg_row and agg_row[0][0] == pytest.approx(3000000.0)
            finally:
                entry.release()
                entry.maybe_close()


def test_c4_curve_consecutive_days_missing_same_tenor_detected(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import curve_sync

    with sqlite3.connect(work_db) as db:
        curve_id = db.execute("SELECT curve_id FROM curve_registry LIMIT 1").fetchone()[0]
        # Delete tenor 10.0 on TWO consecutive open days in the interior of stored coverage.
        days = [r[0] for r in db.execute(
            "SELECT DISTINCT trade_date FROM benchmark_curves WHERE curve_id=? ORDER BY trade_date",
            (curve_id,),
        ).fetchall()]
        assert len(days) >= 5
        d2, d3 = days[1], days[2]
        db.execute("DELETE FROM benchmark_curves WHERE curve_id=? AND trade_date IN (?,?) AND tenor_years=10.0",
                   (curve_id, d2, d3))
        db.commit()

    with closing(open_connection(work_db)) as db:
        cov = curve_sync.stored_coverage(db)
        assert curve_id in cov["per_family_gap"]
        assert cov["per_family_gap"][curve_id] == d2


# --------------------------------------------------------------------------- D
def test_d1_wind_batches_split_by_contiguous_spans():
    from backend.app.providers.gap_planner import BondGapPlan, _wind_batches_for

    plan = BondGapPlan(
        bond_code="232480007.IB", market="IB", action_type="WIND_GAP_ONLY",
        wind_ib_missing_dates=["2026-11-02", "2026-11-05"],
        wind_out_missing_dates=["2026-11-02", "2026-11-05"],
    )
    # Two non-contiguous days -> 2 IB spans + 2 out spans = 4 batches, not 2!
    assert _wind_batches_for(plan, 20) == 4


def test_d4_estimate_fingerprint_invalidated_when_gap_changes(work_db):
    from backend.app.main import create_app

    code = "232480007.IB"
    app = create_app(db_path=work_db, local_token="tok")
    headers = {"X-Local-Token": "tok"}
    with TestClient(app) as client:
        est = client.post("/api/import/estimate", json={
            "bond_codes": [code], "date_start": "2026-11-25", "date_end": "2026-11-26",
            "channel_mode": "DM_ONLY",
        }, headers=headers)
        assert est.status_code == 200
        fp = est.json()["estimate_fingerprint"]

        # Mutate the underlying gap in the DB before creating the plan.
        with sqlite3.connect(work_db) as db:
            db.execute("DELETE FROM dm_valuations WHERE bond_code=? AND trade_date='2026-11-25'", (code,))
            db.commit()

        created = client.post("/api/import/plans", json={
            "bond_codes": [code], "date_start": "2026-11-25", "date_end": "2026-11-26",
            "channel_mode": "DM_ONLY", "estimate_fingerprint": fp,
        }, headers=headers)
        assert created.status_code == 409
        assert created.json()["detail"]["code"] == "ESTIMATE_STALE"


# --------------------------------------------------------------------------- E
def test_e1_shutdown_timeout_does_not_release_execution_lock(work_db, monkeypatch):
    from backend.app.main import create_app
    from backend.app.services import executor_guard

    executor_guard.GUARD.reset_for_tests()
    app = create_app(db_path=work_db, local_token="tok")
    assert executor_guard.owns_execution(work_db)
    # Simulate worker thread still alive after wait() times out.
    monkeypatch.setattr(app.state.import_runner, "stop", lambda: None)
    monkeypatch.setattr(app.state.import_runner, "wait", lambda timeout=10: None)
    monkeypatch.setattr(app.state.import_runner, "worker_alive", lambda: True)
    app.state.on_shutdown()
    assert executor_guard.owns_execution(work_db)
    executor_guard.GUARD.reset_for_tests()


def test_e2_late_auth_browser_complete_does_not_delete_new_account_session(tmp_path, monkeypatch):
    from backend.app import paths
    from backend.app.main import create_app
    from backend.app.providers import dm_credentials
    from backend.app.routers import import_routes

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(paths, "get_data_dir", lambda: data_dir)
    monkeypatch.setattr(dm_credentials, "get_data_dir", lambda: data_dir)
    work = tmp_path / "work.sqlite"
    shutil.copy2(ROOT / "backend" / "resources" / "golden_observatory.sqlite", work)

    app = create_app(db_path=work, local_token="tok")
    headers = {"X-Local-Token": "tok"}

    class FakeMgr:
        auth_timeout = 60
        def launch_auth_browser(self): pass
        def visible_expired(self): return False
        def collect_visible_session(self, bond_code=None):
            return {"cookies": {"sid": "old-account"}, "device_id": "old", "v": "1", "qIntl": "0", "brokerPermissionSet": []}
        def close(self): pass

    monkeypatch.setattr(import_routes, "DMCDPSessionManager", lambda timeout=60: FakeMgr())

    with TestClient(app) as client:
        client.post("/api/settings/dm/credentials", json={"username": "old", "password": "p1"}, headers=headers)
        client.post("/api/settings/dm/auth-browser", headers=headers)

        # While old auth_browser_complete runs business_probe, user switches to NEW account & saves session!
        def slow_probe(self, probe_code="2228006.IB"):
            client.post("/api/settings/dm/credentials", json={"username": "new", "password": "p2"}, headers=headers)
            dm_credentials.save_dm_session({"cookies": {"sid": "new-account"}, "device_id": "new", "v": "1", "qIntl": "0", "brokerPermissionSet": []})
            return {"ok": True, "valuation_rows": 5}

        monkeypatch.setattr(import_routes.DMProvider, "business_probe", slow_probe)
        res = client.post("/api/settings/dm/auth-browser/complete", headers=headers)
        assert res.json()["ok"] is False
        assert res.json()["reason"] == "SESSION_EXPIRED"
        # New account's session MUST NOT have been deleted!
        saved = dm_credentials.load_dm_session()
        assert saved is not None and saved["cookies"]["sid"] == "new-account"
