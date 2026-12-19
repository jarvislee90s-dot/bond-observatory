"""Round-5 §3: valuation missing-state classification, review_only fix, new-bond edges.

Covers 起息 T / 上市晚于 T / 首个估值日 / 老券源空 / 源字段消失 / 只有 YTM / 仅逐笔待核 /
后续补齐, multi-day partial-empty commit and extraction failure zero-write protection.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def work_db(tmp_path):
    target = tmp_path / "work.sqlite"
    shutil.copy2(ROOT / "backend" / "resources" / "golden_observatory.sqlite", target)
    return target


def _provider_batch(days, *, missing_days=(), failed_days=(), price=100.0, extra=None):
    from backend.app.providers.base import NormalizedBatch
    batch = NormalizedBatch()
    for day in days:
        if day in failed_days or day in missing_days:
            continue
        batch.dm_valuations.append({
            "bond_code": "232680045.IB", "trade_date": day, "clean_price": price,
            "ytm_pct": 1.5, "valuation_source": "测试估值",
            "imported_at": "2026-12-17T00:00:00Z",
        })
    if extra:
        batch.dm_trades.extend(extra)
    batch.valuation_evidence = {
        "windows": [{"start": days[0], "end": days[-1], "complete": True}],
        "confirmed_empty_dates": {d: "single_day_explicit_empty" for d in missing_days},
        "failed_dates": list(failed_days),
        "failed_reasons": {d: "valuationYield 解析失败" for d in failed_days},
    }
    return batch


def test_life_edges_after_listing_and_issue(work_db):
    """Valuation expectation starts at the listing date (>= issue date), not before."""
    from backend.app.providers.gap_planner import compute_bond_gap
    from backend.app.db.connection import open_connection

    with closing(open_connection(work_db)) as db:
        bond = dict(db.execute("SELECT * FROM bonds WHERE bond_code='012680492.IB'").fetchone())
        # Bond list date is after issue date in the golden master (or set explicitly).
        bond = {**bond, "issue_date": "2026-01-05", "interest_start": "2026-01-05",
                "list_date": "2026-01-08", "maturity_date": "2030-01-05"}
        gap = compute_bond_gap(db, bond, "2026-01-05", "2026-01-09", "DM_ONLY", False)
        assert gap.dm_expected_from == "2026-01-08"
        assert gap.dm_listing_date == "2026-01-08"
        # Dates before listing are not treated as valuation gaps.
        assert all(d >= "2026-01-08" for d in gap.dm_missing_dates)
        # Window ending before listing: nothing to expect (no false failure).
        early = compute_bond_gap(db, bond, "2026-01-05", "2026-01-07", "DM_ONLY", False)
        assert early.action_type == "SKIP"
        assert early.dm_missing_dates == []


def test_source_field_missing_vs_source_null_vs_extract_failed_are_distinct():
    from backend.app.providers.dm_provider import DMProvider
    rows = [
        {"bondCode": "1.IB", "bondShortName": "缺字段", "comUniCode": 1, "comFullName": "X",
         "bondUniCode": 1, "remainingTenor": "2Y", "issueScale": "1"},
        {"bondCode": "2.IB", "bondShortName": "源空", "comUniCode": 1, "comFullName": "X",
         "bondUniCode": 2, "remainingTenor": "2Y", "issueScale": "1", "cbYte": "--", "cbYtm": ""},
        {"bondCode": "3.IB", "bondShortName": "坏值", "comUniCode": 1, "comFullName": "X",
         "bondUniCode": 3, "remainingTenor": "2Y", "issueScale": "1", "cbYte": "abc", "cbYtm": "not-a-number"},
    ]
    from backend.app.providers.issuer_pool import source_filters_from_request
    import httpx
    def handler(request):
        body = json.loads(request.content)
        return httpx.Response(200, json={"code": 0, "message": "success", "data": {
            "pageNum": 1, "pageSize": 200, "pages": 1, "total": len(rows),
            "hasNextPage": False, "hasPreviousPage": False, "list": rows}})
    provider = DMProvider(session={"cookies": {"device_id": "u"}, "device_id": "u", "v": "1",
                                   "qIntl": "0", "brokerPermissionSet": []},
                          transport=httpx.MockTransport(handler))
    result = provider.search_issuer_bonds("X", 1, filters={"tenor_min": None, "tenor_max": None})
    by_name = {i["short_name"]: i for i in result["items"]}
    assert by_name["缺字段"]["source_valuation_state"] == {"YTE": "not_queried", "YTM": "not_queried"}
    assert by_name["源空"]["source_valuation_state"] == {"YTE": "source_null", "YTM": "source_null"}
    assert by_name["坏值"]["source_valuation_state"] == {"YTE": "extract_failed", "YTM": "extract_failed"}


def test_only_ytm_source_value_works_for_maturity_and_excludes_exercise(work_db):
    """A date with only YTM present: YTM basis valid, YTE basis missing (not backfilled)."""
    from backend.app.providers.issuer_pool import candidate_from_detail
    from backend.app.providers.dm_provider import filter_candidates
    identity = {"bond_code": "X.IB", "short_name": "x", "issuer": "i", "market": "IB",
                "com_uni_code": 1, "bond_uni_code": 1, "rating": None, "public_offering": 1}
    raw = {"bondCode": "X.IB", "bondUniCode": 1, "bondShortName": "x", "comUniCode": 1,
           "comFullName": "i", "remainingTenor": "13D+2.00Y", "issueScale": "1",
           "cbYte": "--", "cbYtm": "1.90", "maturityDate": "2030-01-01"}
    view = candidate_from_detail(raw, identity)
    view["callable_flag"] = 1
    assert view["source_valuation_state"]["YTE"] == "source_null"
    assert view["source_valuation_state"]["YTM"] == "valid"
    # Maturity basis sees 1.90 and 13D+2Y > 1y.
    r_ytm = filter_candidates([dict(view)], {"basis": "maturity", "tenor_min": 1.0,
                                              "yield_min": 1.8, "yield_max": 2.0})
    assert r_ytm["total"] == 1
    # Exercise basis (default for callable) sees no YTE: counted missing, excluded.
    r_yte = filter_candidates([dict(view)], {"basis": "default", "tenor_min": None,
                                              "tenor_max": None,
                                              "yield_min": 1.8, "yield_max": 2.0})
    assert r_yte["total"] == 0
    assert r_yte["missing"]["yield"] == 1 and r_yte["missing"]["yield_source_empty"] == 1


def test_review_only_dates_are_checked_independently_of_missing(work_db):
    """Fix the round-4 review_only bug: review-only dates that were never in missing."""
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner
    from tests.backend.test_import_runner import _wait

    code = "232680045.IB"
    day = "2026-12-02"
    with sqlite3.connect(work_db) as db:
        db.execute("INSERT OR REPLACE INTO dm_valuations(bond_code,trade_date,clean_price,imported_at) "
                   "VALUES(?,?,?,?)", (code, day, 100.2, "2026-12-17T00:00:00Z"))
        db.execute("INSERT INTO import_plan_items(plan_id,bond_code,action_type,status,checkpoint_json,updated_at) "
                   "VALUES('oldplan',?,'INCREMENTAL','DONE',?,?)",
                   (code, json.dumps({"review_dates": [day], "pagination_interrupted_dates": [day]}), "t"))
        db.commit()
    from backend.app.providers.gap_planner import compute_bond_gap
    with closing(open_connection(work_db)) as db:
        bond = dict(db.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone())
        gap = compute_bond_gap(db, bond, day, day, "DM_ONLY", False)
    # The valued date has no missing gap; the checkpoint evidence still puts it in review.
    assert gap.dm_missing_dates == []
    assert gap.dm_review_dates == [day]

    # Runner must accept a trade answer (or valuation) for the review-only date, not fail
    # with an empty required_val list.
    calls = []
    class TradeOnly:
        driver = "none"
        def fetch(self, params):
            calls.append((params["start"], params["end"]))
            b = NormalizedBatch()
            b.dm_trades.append({
                "dedup_hash": "revhash-1", "bond_code": code, "trade_date": day,
                "trade_time": "10:00:00", "channel": "银行间", "clean_price": 100.2,
                "ytm_pct": 1.5, "yte_pct": None, "display_yield_pct": 1.5,
                "yield_basis": "YTM", "tenor_years": 2.0, "tenor_source": "DM 同日平台期限",
                "seq_in_bucket": 1, "imported_at": "2026-12-17T00:00:00Z",
            })
            b.valuation_evidence = {"windows": [{"start": params["start"], "end": params["end"],
                                                 "complete": True}],
                                    "trades_complete": True,
                                    "confirmed_empty_dates": {}, "failed_dates": {},
                                    "failed_reasons": {}}
            return b
        def close(self): pass

    with closing(open_connection(work_db)) as db:
        plan = import_engine.create_plan(db, channel_mode="DM_ONLY", backfill_wind_gaps=False,
                                         date_start=day, date_end=day, bonds=[bond])
        import_engine.start_plan(db, plan["plan_id"])
    runner = ImportRunner(work_db, provider_factory=lambda p, o: TradeOnly())
    runner.dispatch(plan["plan_id"])
    runner.wait(20)
    finished = _wait(runner, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert finished["status"] == "COMPLETED", finished
    assert calls == [(day, day)]


def test_row_based_partial_empty_dates_written_and_visible_in_checkpoint(work_db):
    """5 days, first two confirmed empty, last three valued: 3 valuation rows written."""
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner
    from tests.backend.test_import_runner import _wait, _plan

    code = "232680045.IB"
    days = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07"]
    with sqlite3.connect(work_db) as db:
        db.execute("DELETE FROM dm_valuations WHERE bond_code=? AND trade_date BETWEEN ? AND ?",
                   (code, days[0], days[-1]))
        db.commit()

    class Partial:
        driver = "none"
        def fetch(self, params):
            b = NormalizedBatch()
            for day in days[2:]:
                b.dm_valuations.append({
                    "bond_code": code, "trade_date": day, "clean_price": 100.0,
                    "ytm_pct": 1.5, "valuation_source": "测试估值", "imported_at": "t"})
            b.valuation_evidence = {
                "windows": [{"start": params["start"], "end": params["end"], "complete": True}],
                "confirmed_empty_dates": {days[0]: "single_day_explicit_empty",
                                          days[1]: "single_day_explicit_empty"},
                "failed_dates": {}, "failed_reasons": {},
            }
            return b
        def close(self): pass

    with closing(open_connection(work_db)) as db:
        plan = _plan(db, [code], days[0], days[-1])
        import_engine.start_plan(db, plan["plan_id"])
    runner = ImportRunner(work_db, provider_factory=lambda p, o: Partial())
    runner.dispatch(plan["plan_id"])
    runner.wait(20)
    finished = _wait(runner, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert finished["status"] == "COMPLETED"
    item = finished["items"][0]
    checkpoint = json.loads(item["checkpoint_json"])
    assert checkpoint["confirmed_empty_dates"] == sorted(days[:2])
    assert checkpoint["partial_valuation_dates"] == sorted(days[:2])
    with sqlite3.connect(work_db) as db:
        rows = db.execute("SELECT trade_date FROM dm_valuations WHERE bond_code=? AND trade_date BETWEEN ? AND ? ORDER BY trade_date",
                          (code, days[0], days[-1])).fetchall()
    assert [r[0] for r in rows] == days[2:]
    # No zero-valued placeholder rows were manufactured for the empty days.
    assert db.execute("SELECT count(*) FROM dm_valuations WHERE clean_price=0").fetchone()[0] == 0


def test_extraction_failure_on_one_day_aborts_whole_bond_and_preserves_history(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner
    from tests.backend.test_import_runner import _wait, _plan

    code = "232680045.IB"
    days = ["2026-12-01", "2026-12-02", "2026-12-03"]
    with sqlite3.connect(work_db) as db:
        db.execute("DELETE FROM dm_valuations WHERE bond_code=? AND trade_date BETWEEN ? AND ?",
                   (code, days[0], days[-1]))
        db.execute("INSERT OR REPLACE INTO dm_valuations(bond_code,trade_date,clean_price,imported_at) "
                   "VALUES(?,?,?,?)", (code, "2026-11-30", 100.1, "2026-12-17T00:00:00Z"))
        db.commit()

    class MiddleFail:
        driver = "none"
        def fetch(self, params):
            b = NormalizedBatch()
            b.dm_valuations.append({
                "bond_code": code, "trade_date": days[2], "clean_price": 100.0,
                "ytm_pct": 1.5, "valuation_source": "测试估值", "imported_at": "t"})
            b.valuation_evidence = {
                "windows": [{"start": params["start"], "end": params["end"], "complete": True}],
                "confirmed_empty_dates": {days[0]: "single_day_explicit_empty"},
                "failed_dates": [days[1]], "failed_reasons": {days[1]: "valuationYield 解析失败"},
            }
            return b
        def close(self): pass

    with closing(open_connection(work_db)) as db:
        plan = _plan(db, [code], days[0], days[-1])
        import_engine.start_plan(db, plan["plan_id"])
    runner = ImportRunner(work_db, provider_factory=lambda p, o: MiddleFail())
    runner.dispatch(plan["plan_id"])
    runner.wait(20)
    finished = _wait(runner, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert finished["status"] == "PAUSED_USER"
    assert finished["items"][0]["status"] == "FAILED"
    with sqlite3.connect(work_db) as db:
        new_rows = db.execute(
            "SELECT count(*) FROM dm_valuations WHERE bond_code=? AND trade_date BETWEEN ? AND ?",
            (code, days[0], days[-1])).fetchone()[0]
        old = db.execute("SELECT clean_price FROM dm_valuations WHERE bond_code=? AND trade_date='2026-11-30'",
                         (code,)).fetchone()[0]
    assert new_rows == 0 and old == 100.1
