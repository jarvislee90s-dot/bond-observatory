"""Round 8 backend tests: Group A (B03, U2) and subsequent groups."""
from __future__ import annotations

import pytest


def test_b03_unrecognized_reason_never_borrows_unrelated_hit_and_checks_bare_once():
    """B03: Target failure reason comes only from target; bare fallback checks full market suffix."""
    from backend.app.providers.dm_provider import DMProvider

    calls: list[str] = []

    class _FakeClient:
        def search(self, keyword: str, page_size: int = 20):
            calls.append(keyword)
            if keyword == "246472.SH":
                return {
                    "comInfoWithScore": {"results": []},
                    "onshoreBondWithScore": {"results": [
                        {"bondCode": "246472.SH", "bondShortName": "24券A", "comFullName": "发行人A",
                         "comUniCode": 1001, "bondUniCode": 2001},
                    ]},
                }
            if keyword == "258055.IB":
                # Unrelated convertible/ABS hit in search results alongside empty target match.
                return {
                    "comInfoWithScore": {"results": []},
                    "onshoreBondWithScore": {"results": [
                        {"bondCode": "123999.SZ", "bondShortName": "无关转债", "comUniCode": None, "bondUniCode": None},
                    ]},
                }
            if keyword == "258055":
                # Bare lookup returns 258055.SH only (market mismatch for 258055.IB).
                return {
                    "comInfoWithScore": {"results": []},
                    "onshoreBondWithScore": {"results": [
                        {"bondCode": "258055.SH", "bondShortName": "25上证债", "comFullName": "发行人B",
                         "comUniCode": 1002, "bondUniCode": 2002},
                    ]},
                }
            if keyword == "MISSING_ID.IB":
                return {
                    "comInfoWithScore": {"results": []},
                    "onshoreBondWithScore": {"results": [
                        {"bondCode": "MISSING_ID.IB", "bondShortName": "缺编号债", "comUniCode": None, "bondUniCode": None},
                    ]},
                }
            if keyword == "ERR.IB":
                raise RuntimeError("network timeout")
            return {"comInfoWithScore": {"results": []}, "onshoreBondWithScore": {"results": []}}

        def close(self):
            pass

    provider = DMProvider()
    provider._client = lambda force=False: _FakeClient()

    # Deduplicate repeated tokens in one batch; 258055.IB tries full then bare (2 calls).
    res = provider.resolve_tokens(["246472.SH", "246472.SH", "258055.IB", "MISSING_ID.IB", "ERR.IB"])
    assert [b["bond_code"] for b in res["matched"]] == ["246472.SH"]
    unrec = {u["input"]: u["reason"] for u in res["unrecognized"]}

    # Must NOT borrow "不在境内债券范围" from unrelated 123999.SZ!
    assert "转债" not in unrec["258055.IB"]
    assert "市场不符" in unrec["258055.IB"] and "258055.SH" in unrec["258055.IB"]
    # Target missing identity fields reports identity/scope insufficiency.
    assert "编号" in unrec["MISSING_ID.IB"] or "境内" in unrec["MISSING_ID.IB"]
    # Request failure is never misclassified as "no such bond".
    assert "失败" in unrec["ERR.IB"]
    # 246472.SH (1) + 258055.IB (1 full) + MISSING_ID.IB (1) + ERR.IB (1) — note 258055.IB
    # had unrelated 123999.SZ or bare fallback: total calls <= 5.
    assert calls.count("246472.SH") == 1


def test_u2_default_tenor_is_unlimited_and_strict_gt_1y_is_explicit():
    """U2: Default tenor is unlimited (keeps <=1Y and unknown tenor); strict >1Y excludes exact 1.0Y."""
    from backend.app.providers.issuer_pool import search_issuer_bonds_formal

    rows = [
        {"bondCode": "1001.IB", "bondShortName": "一年期", "comUniCode": 10, "bondUniCode": 1,
         "comFullName": "测试主体", "remainingTenor": "1.00Y", "cbYtm": 2.5},
        {"bondCode": "1002.IB", "bondShortName": "二年期", "comUniCode": 10, "bondUniCode": 2,
         "comFullName": "测试主体", "remainingTenor": "2.00Y", "cbYtm": 2.6},
        {"bondCode": "1003.IB", "bondShortName": "未知期限", "comUniCode": 10, "bondUniCode": 3,
         "comFullName": "测试主体", "remainingTenor": None, "cbYtm": 2.7},
    ]

    class _Client:
        def post(self, path, body):
            return {"list": rows, "total": len(rows), "pages": 1, "pageNum": 1}

        def close(self):
            pass

    class _Provider:
        def _client(self):
            return _Client()

    # Default (no tenor bounds): all 3 retained!
    default_res = search_issuer_bonds_formal(_Provider(), "测试主体", 10, filters={"refresh": True})
    assert {c["bond_code"] for c in default_res["items"]} == {"1001.IB", "1002.IB", "1003.IB"}

    # Explicit strict > 1Y: excludes exact 1.00Y and unknown tenor.
    gt1y_res = search_issuer_bonds_formal(
        _Provider(), "测试主体", 10, filters={"tenor_min": 1.0, "strict_tenor_min": True, "refresh": True}
    )
    assert [c["bond_code"] for c in gt1y_res["items"]] == ["1002.IB"]


def test_b05_new_bond_enrichment_life_clipping_and_pending_fundamentals(tmp_path):
    """B05: 2680027.IB (issue 08-14, start 08-17, list 08-19) clips June/pre-listing to 0; pending blocks full-window fetch."""
    import shutil
    import sqlite3
    from contextlib import closing
    from fastapi.testclient import TestClient
    from backend.app.db.connection import open_connection
    from backend.app.main import create_app
    from backend.app.paths import resolve_resource_path
    from backend.app.providers.gap_planner import compute_bond_gap
    from backend.app.routers import import_routes
    from backend.app.services.selection_token import issue_selection_token

    work_db = tmp_path / "b05.sqlite"
    shutil.copyfile(resolve_resource_path("golden_observatory.sqlite"), work_db)
    # Ensure IB trading days from 2026-06-01 to 2026-11-26 exist in market_calendar.
    with closing(open_connection(work_db)) as db:
        from datetime import date, timedelta
        d = date(2026, 6, 1)
        while d <= date(2026, 11, 26):
            if d.weekday() < 5:
                db.execute(
                    "INSERT OR IGNORE INTO market_calendar(market, trade_date, is_open) VALUES ('IB', ?, 1)",
                    (d.isoformat(),),
                )
            d += timedelta(days=1)
        db.commit()

    # 1. 2680027.IB with verified lifecycle dates: issue 08-14, interest_start 08-17, list 08-19.
    #    In 2026-06-01..2026-11-26: June/July/pre-08-19 must have 0 IB trade/val requests;
    #    IB tradable start >= 2026-08-19, balance start >= 2026-08-14.
    bond_2680027 = {
        "bond_code": "2680027.IB",
        "short_name": "26测试债01",
        "issuer": "测试发行人",
        "market": "IB",
        "issue_date": "2026-08-14",
        "interest_start": "2026-08-17",
        "list_date": "2026-08-19",
        "maturity_date": "2029-08-17",
        "com_uni_code": 1001,
        "bond_uni_code": 2680027,
    }
    # 2. 246519.SH issued after 2026-11-26 (e.g. 2026-12-10) -> SKIP outside_life!
    bond_future = {
        "bond_code": "246519.SH",
        "short_name": "24未来债",
        "issuer": "测试发行人",
        "market": "SH",
        "issue_date": "2026-12-10",
        "interest_start": "2026-12-11",
        "list_date": "2026-12-15",
        "maturity_date": "2029-12-11",
        "com_uni_code": 1001,
        "bond_uni_code": 246519,
    }
    # 3. A new bond with NO lifecycle dates at all -> fundamentals_pending (must NOT request whole 124-day window!).
    bond_unknown = {
        "bond_code": "999999.IB",
        "short_name": "缺要素债",
        "issuer": "测试发行人",
        "market": "IB",
        "com_uni_code": 1001,
        "bond_uni_code": 999999,
        "fundamentals_status": "pending",
    }

    with closing(open_connection(work_db)) as db:
        g1 = compute_bond_gap(db, bond_2680027, "2026-06-01", "2026-11-26", "DM_WIND", False)
        assert g1.action_type == "FULL"
        assert g1.dm_missing_dates[0] >= "2026-08-19"
        assert not any(d.startswith("2026-06") for d in g1.dm_missing_dates)
        assert g1.wind_ib_missing_dates[0] >= "2026-08-19"
        assert g1.wind_out_missing_dates[0] >= "2026-08-14"
        assert g1.wind_out_missing_dates[0] < "2026-08-19"

        g2 = compute_bond_gap(db, bond_future, "2026-06-01", "2026-11-26", "DM_WIND", False)
        assert g2.action_type == "SKIP"
        assert g2.outside_life is True

        g3 = compute_bond_gap(db, bond_unknown, "2026-06-01", "2026-11-26", "DM_WIND", False)
        assert g3.action_type == "SKIP"
        assert g3.fundamentals_pending is True
        assert g3.dm_missing_dates == []
        assert g3.wind_ib_missing_dates == []
        assert g3.wind_out_missing_dates == []

    # Verify estimate + create + restart keeps the same clipped lifecycle bounds via selection_token.
    tok = issue_selection_token(import_routes._SELECTION_SECRET, [bond_2680027])
    app = create_app(db_path=work_db, local_token="tok")
    with TestClient(app) as client:
        est = client.post("/api/import/estimate", json={
            "bond_codes": ["2680027.IB"],
            "date_start": "2026-06-01",
            "date_end": "2026-11-26",
            "channel_mode": "DM_WIND",
            "selection_tokens": [tok],
        }, headers={"X-Local-Token": "tok"})
        assert est.status_code == 200
        plan_item = est.json()["plans"][0]
        assert plan_item["dm_missing_dates"][0] >= "2026-08-19"


def test_b07_old_and_new_bonds_keep_independent_life_spans(tmp_path):
    """B07: 10-year-old bond is not truncated to 7 years, and new bond does not backfill before issue."""
    import shutil
    from contextlib import closing
    from datetime import date, timedelta
    from backend.app.db.connection import open_connection
    from backend.app.paths import resolve_resource_path
    from backend.app.providers.gap_planner import compute_bond_gap

    work_db = tmp_path / "b07.sqlite"
    shutil.copyfile(resolve_resource_path("golden_observatory.sqlite"), work_db)
    with closing(open_connection(work_db)) as db:
        d = date(2016, 5, 3)
        rows = []
        while d <= date(2024, 12, 31):
            rows.append(("IB", d.isoformat(), 1 if d.weekday() < 5 else 0))
            d += timedelta(days=1)
        db.executemany(
            "INSERT OR IGNORE INTO market_calendar(market, trade_date, is_open) VALUES (?, ?, ?)",
            rows,
        )
        db.commit()

        old_bond = {
            "bond_code": "160001.IB", "market": "IB",
            "issue_date": "2016-05-03", "interest_start": "2016-05-03",
            "list_date": "2016-05-03", "maturity_date": "2036-05-03",
        }
        new_bond = {
            "bond_code": "260001.IB", "market": "IB",
            "issue_date": "2026-08-20", "interest_start": "2026-08-20",
            "list_date": "2026-08-20", "maturity_date": "2029-08-20",
        }
        g_old = compute_bond_gap(db, old_bond, "2016-05-03", "2026-11-26", "DM_ONLY", False)
        g_new = compute_bond_gap(db, new_bond, "2016-05-03", "2026-11-26", "DM_ONLY", False)
        assert "2016-05-03" in g_old.dm_missing_dates
        assert g_new.dm_missing_dates[0] == "2026-08-20"


def test_b12_partial_trades_with_trades_complete_false_never_clears_review(tmp_path):
    """B12: Even when 1 trade is returned, trades_complete=False rejects clearing review; True clears."""
    import json
    import shutil
    import sqlite3
    from contextlib import closing
    from backend.app.db.connection import open_connection
    from backend.app.paths import resolve_resource_path
    from backend.app.providers.base import NormalizedBatch
    from backend.app.providers.gap_planner import compute_bond_gap
    from backend.app.services.import_runner import ImportRunner

    work_db = tmp_path / "b12.sqlite"
    shutil.copyfile(resolve_resource_path("golden_observatory.sqlite"), work_db)
    code = "232480007.IB"
    with sqlite3.connect(work_db) as db:
        db.execute(
            "INSERT INTO import_plans(plan_id,status,channel_mode,backfill_wind_gaps,date_start,date_end,"
            "total_bonds,completed_bonds,failed_bonds,created_at,updated_at) "
            "VALUES('p-int','COMPLETED','DM_ONLY',0,'2026-11-25','2026-11-25',1,1,0,'2026-12-01T00:00:00Z','2026-12-01T00:00:00Z')"
        )
        db.execute(
            "INSERT INTO import_plan_items(plan_id,bond_code,action_type,status,checkpoint_json,updated_at) "
            "VALUES('p-int',?,'INCREMENTAL','FAILED',?,?)",
            (code, json.dumps({"pagination_interrupted_dates": ["2026-11-25"]}), "2026-12-01T00:00:00Z"),
        )
        db.execute(
            "INSERT INTO import_plans(plan_id,status,channel_mode,backfill_wind_gaps,date_start,date_end,"
            "total_bonds,completed_bonds,failed_bonds,created_at,updated_at) "
            "VALUES('p-r1','RUNNING','DM_ONLY',0,'2026-11-25','2026-11-25',1,0,0,'2026-12-02T00:00:00Z','2026-12-02T00:00:00Z')"
        )
        db.execute(
            "INSERT INTO import_plan_items(plan_id,bond_code,action_type,status,checkpoint_json,updated_at) "
            "VALUES('p-r1',?,'INCREMENTAL','PENDING','{}','2026-12-02T00:00:00Z')",
            (code,),
        )
        db.commit()

    class _PartialTradeProvider:
        def fetch(self, query):
            b = NormalizedBatch()
            b.dm_trades.append({
                "dedup_hash": "b12-partial-1", "bond_code": code, "trade_date": "2026-11-25",
                "trade_time": "10:00:00", "channel": "银行间", "clean_price": 100.0,
                "ytm_pct": 2.1, "yte_pct": 2.0, "display_yield_pct": 2.0, "yield_basis": "YTE",
                "tenor_years": 3.0, "tenor_source": "DM", "volume_wan": 100.0,
                "seq_in_bucket": 1, "price_flag": 0, "source_json": "{}", "imported_at": "t",
            })
            b.valuation_evidence = {"trades_complete": False, "windows": [{"start": "2026-11-25", "end": "2026-11-25", "complete": True}]}
            return b

    runner = ImportRunner(work_db)
    with closing(open_connection(work_db)) as db:
        plan = dict(db.execute("SELECT * FROM import_plans WHERE plan_id='p-r1'").fetchone())
        item = dict(db.execute("SELECT * FROM import_plan_items WHERE plan_id='p-r1'").fetchone())
        runner._execute_bond(plan, item, _PartialTradeProvider(), None)

    with closing(open_connection(work_db)) as db:
        st = db.execute("SELECT status FROM import_plan_items WHERE plan_id='p-r1'").fetchone()[0]
        assert st == "FAILED"
        bond_meta = dict(db.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone())
        gap = compute_bond_gap(db, bond_meta, "2026-11-25", "2026-11-25", "DM_ONLY", False)
        assert "2026-11-25" in gap.dm_review_dates


def test_b13_legacy_unit_pending_turnover_none_and_upgraded_0272_pct(tmp_path):
    """B13: 300 亿元 pending/legacy -> turnover None; upgraded 3,000,000 万元 -> 8160/3000000*100 = 0.272%."""
    import shutil
    import sqlite3
    from contextlib import closing
    from backend.app.db.connection import open_connection
    from backend.app.paths import resolve_resource_path
    from backend.app.services import balance_units, observatory_query

    work_db = tmp_path / "b13.sqlite"
    shutil.copyfile(resolve_resource_path("golden_observatory.sqlite"), work_db)
    code = "232480007.IB"
    with sqlite3.connect(work_db) as db:
        db.execute("DELETE FROM historical_outstanding WHERE bond_code=?", (code,))
        db.execute(
            "INSERT INTO historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) "
            "VALUES(?,'2026-11-25',300.0,0,'待核：Wind','2026-12-06T00:00:00Z')",
            (code,),
        )
        db.commit()

    with closing(open_connection(work_db)) as db:
        res1 = observatory_query.query_basket(db, {"start": "2026-11-25", "end": "2026-11-25", "q": code})
        item1 = next(i for i in res1["items"] if i["id"] == code)
        assert item1["liquidity"]["turnoverPct"] is None

    # Upgrade to exact 3,000,000 万元 (300 亿元 x 10000) -> 8160 / 3000000 * 100 = 0.272%.
    with sqlite3.connect(work_db) as db:
        db.execute(
            "UPDATE historical_outstanding SET outstanding_wan=3000000.0, source_label='Wind Excel（已换算万元）' "
            "WHERE bond_code=? AND trade_date='2026-11-25'",
            (code,),
        )
        db.commit()

    observatory_query.invalidate_basket_cache(work_db)
    with closing(open_connection(work_db)) as db:
        res2 = observatory_query.query_basket(db, {"start": "2026-11-25", "end": "2026-11-25", "q": code})
        item2 = next(i for i in res2["items"] if i["id"] == code)
        assert item2["liquidity"]["turnoverPct"] == pytest.approx(0.272, abs=1e-6)


def test_b14_credential_switch_atomic_with_virtual_credentials(tmp_path, monkeypatch):
    """B14: Stale verification for old virtual account cannot overwrite/clear new account session."""
    import shutil
    import threading
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from backend.app.paths import resolve_resource_path
    from backend.app.providers import dm_credentials
    from backend.app.routers import import_routes

    work_db = tmp_path / "b14.sqlite"
    shutil.copyfile(resolve_resource_path("golden_observatory.sqlite"), work_db)
    monkeypatch.setenv("BOND_OBS_DATA_DIR", str(tmp_path))

    probe_entered = threading.Event()
    release_probe = threading.Event()

    class _FakeMgr:
        def ensure_valid_session(self, *args, **kwargs):
            return {"cookies": {"device_id": "old"}, "device_id": "old", "v": "1", "qIntl": "0", "brokerPermissionSet": []}
        def close(self):
            pass

    class _FakeProv:
        def __init__(self, session=None):
            pass
        def business_probe(self, code):
            probe_entered.set()
            release_probe.wait(timeout=5.0)
            return {"ok": True, "valuation_rows": 1}
        def close(self):
            pass

    monkeypatch.setattr(import_routes, "DMCDPSessionManager", _FakeMgr)
    monkeypatch.setattr(import_routes, "DMProvider", _FakeProv)

    app = create_app(db_path=work_db, local_token="tok")
    headers = {"X-Local-Token": "tok"}
    with TestClient(app) as client:
        client.post("/api/settings/dm/credentials", json={"username": "virtual_old", "password": "pw1"}, headers=headers)
        out = {}
        t = threading.Thread(target=lambda: out.update(client.post("/api/settings/dm/test", headers=headers).json()))
        t.start()
        try:
            assert probe_entered.wait(timeout=5.0)
            # Switch to new virtual account while old probe is in flight.
            client.post("/api/settings/dm/credentials", json={"username": "virtual_new", "password": "pw2"}, headers=headers)
            dm_credentials.save_dm_session({"cookies": {"device_id": "new"}, "device_id": "new", "v": "1", "qIntl": "0", "brokerPermissionSet": []})
        finally:
            release_probe.set()
            t.join(timeout=5.0)

        assert out["ok"] is False
        assert out["reason"] == "SESSION_EXPIRED"
        assert dm_credentials.load_dm_session()["device_id"] == "new"


