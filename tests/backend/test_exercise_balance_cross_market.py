"""149358.SZ exercise balance: cross-market calendar + period-end denominator.

Counterexamples:
- An SZ bond's five post-exercise sessions must come from the SZ calendar,
  never the IB calendar (the two calendars differ on some weekdays).
- The basket turnover denominator is the period-end outstanding balance
  (latest historical_outstanding on/before the period end), not the
  exercise-date or issue balance.
"""
from __future__ import annotations

import shutil
import sqlite3

from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.db.connection import open_connection
from backend.app.services.observatory_query import get_selection, query_basket
from tests.backend.conftest import GOLDEN, TOKEN

CODE = "149358.SZ"  # SZ, first exercise 2026-01-22


def _fresh(tmp_path):
    target = tmp_path / "db.sqlite"
    shutil.copy2(GOLDEN, target)
    return target


def test_exercise_balance_uses_own_market_calendar_not_ib(tmp_path):
    db = _fresh(tmp_path)
    conn = open_connection(db, readonly=True)
    try:
        sel = get_selection(conn, {"ids": [CODE], "start": "2026-01-22", "end": "2026-01-30"})
    finally:
        conn.close()
    item = next(i for i in sel["selectedItems"] if i["id"] == CODE)
    assert item["market"] == "SZ"
    post = item["postExerciseBalance"]
    # SZ and IB open-day sets coincide on 2026-01-23..30 in golden, so guard
    # the contract itself: window days must be SZ open days, term portion
    # deadline must be the exercise-portion deadline, balances positive.
    assert post["exerciseDate"] == "2026-01-22"
    assert [d for d, _ in post["days"]] == [
        "2026-01-23", "2026-01-26", "2026-01-27", "2026-01-28", "2026-01-29"]
    assert all(status == "positive" for _, status in post["days"])
    assert post["firstPositiveDate"] == "2026-01-23"
    assert item["termPortions"]["portions"][0]["deadline"] == "2027-01-22"
    # Calendar returned must separate SZ opens from IB opens correctly.
    assert "2026-01-23" in sel["calendar"]["SZ"]
    assert "2026-01-24" in sel["closedCalendar"]["SZ"]


def test_exercise_balance_cross_market_counterexample_ib_calendar_would_shift(tmp_path):
    """Make IB calendar diverge from SZ: closing IB on 2026-01-26 must not
    move the SZ bond's window (it would under an IB-calendar implementation)."""
    db = _fresh(tmp_path)
    conn = sqlite3.connect(db)
    conn.execute(
        "UPDATE market_calendar SET is_open=0 WHERE market='IB' AND trade_date='2026-01-26'")
    conn.execute(
        "INSERT INTO market_calendar(market,trade_date,is_open) VALUES('IB','2026-01-24',1) "
        "ON CONFLICT(market,trade_date) DO UPDATE SET is_open=1")
    conn.commit(); conn.close()
    conn = open_connection(db, readonly=True)
    try:
        sel = get_selection(conn, {"ids": [CODE], "start": "2026-01-22", "end": "2026-01-30"})
    finally:
        conn.close()
    item = next(i for i in sel["selectedItems"] if i["id"] == CODE)
    assert [d for d, _ in item["postExerciseBalance"]["days"]] == [
        "2026-01-23", "2026-01-26", "2026-01-27", "2026-01-28", "2026-01-29"]


def test_basket_turnover_pct_uses_period_end_denominator_in_both_windows(tmp_path):
    """Inject one effective exchange daily row inside BOTH windows, then
    assert the actual API turnoverPct in each window: same numerator,
    different period-end denominator, therefore different turnoverPct."""
    import pytest

    db = _fresh(tmp_path)
    face = 5.5  # wan, single row below; golden has no SZ exchange rows for CODE
    conn = sqlite3.connect(db)
    assert conn.execute(
        "SELECT count(*) FROM dm_exchange_daily WHERE bond_code=?", (CODE,)).fetchone()[0] == 0
    conn.execute(
        "INSERT INTO dm_exchange_daily(bond_code,trade_date,avg_clean_price,face_volume_wan,"
        "amount_wan,trade_count,source_label,source_json,imported_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (CODE, "2026-01-22", 100.5, face, 552.75, 1, "DM 日成交均价", "{}", "2026-12-06T00:00:00Z"))
    conn.commit()
    # Denominators straight from the (copied) DB, per window end.
    early_den = conn.execute(
        "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code=? "
        "AND trade_date<='2026-01-22' ORDER BY trade_date DESC LIMIT 1", (CODE,)).fetchone()[0]
    full_den = conn.execute(
        "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code=? "
        "AND trade_date<='2026-11-26' ORDER BY trade_date DESC LIMIT 1", (CODE,)).fetchone()[0]
    conn.close()
    assert early_den == 11.0 and full_den == 6.67661 and early_den != full_den
    expected_early = face * 100.0 / early_den
    expected_full = face * 100.0 / full_den
    assert expected_early != pytest.approx(expected_full)

    headers = {"X-Local-Token": TOKEN, "Origin": "tauri://localhost"}
    with TestClient(create_app(db_path=db, local_token=TOKEN)) as client:
        early = client.post("/api/observatory/basket/query", headers=headers, json={
            "ids": [CODE], "sort_start": "2025-01-01", "sort_end": "2026-01-22"}).json()
        full = client.post("/api/observatory/basket/query", headers=headers, json={
            "ids": [CODE], "sort_start": "2025-01-01", "sort_end": "2026-11-26"}).json()
    assert early["total"] == 1 and full["total"] == 1
    early_pct = early["items"][0]["liquidity"]["turnoverPct"]
    full_pct = full["items"][0]["liquidity"]["turnoverPct"]
    assert early["items"][0]["liquidity"]["faceWan"] == pytest.approx(face)
    assert full["items"][0]["liquidity"]["faceWan"] == pytest.approx(face)
    assert early_pct == pytest.approx(expected_early)
    assert full_pct == pytest.approx(expected_full)
    assert early_pct != pytest.approx(full_pct)


def test_write_after_commit_refreshes_basket_and_meta_caches(tmp_path):
    """Normal write path (HTTP preview+commit) must refresh cached reads:
    basket search/total and meta facets exposed after commit reflect the
    newly imported bond's category, not the pre-commit snapshot."""
    from backend.app.services.package_io import export_package, preview_package

    source = tmp_path / "src.sqlite"
    shutil.copy2(GOLDEN, source)
    # Give the imported bond a category absent from the empty target so the
    # pre-commit facet cache provably lacks it and the post-commit facets
    # can only appear if the cache was refreshed by the write.
    probe = sqlite3.connect(source)
    probe.execute("UPDATE bonds SET category='缓存刷新测试类别' WHERE bond_code='102682614.IB'")
    probe.commit(); probe.close()
    pkg = tmp_path / "pack.sqlite"
    export_package(source, "sqlite", ["102682614.IB"], False, pkg)
    db = tmp_path / "t.sqlite"
    from backend.app.db.connection import init_database
    init_database(db)
    headers = {"X-Local-Token": TOKEN, "Origin": "tauri://localhost"}
    app = create_app(db_path=db, local_token=TOKEN)
    with TestClient(app) as client:
        meta_before = client.get("/api/observatory/meta", headers=headers).json()
        listed_before = client.post("/api/observatory/basket/query", headers=headers,
                                    json={"search": "102682614.IB"}).json()
        assert listed_before["total"] == 0
        with pkg.open("rb") as fh:
            preview = client.post("/api/packages/preview", headers=headers,
                                  files={"file": ("pack.sqlite", fh, "application/vnd.sqlite3")})
        assert preview.status_code == 200, preview.text
        commit = client.post("/api/packages/commit", headers=headers,
                             json={"preview_token": preview.json()["preview_token"]})
        assert commit.status_code == 200, commit.text
        assert commit.json()["inserted_by_table"]["bonds"] == 1
        listed_after = client.post("/api/observatory/basket/query", headers=headers,
                                   json={"search": "102682614.IB"}).json()
        # Cache must have been invalidated by the write: facets/total change.
        assert listed_after["total"] == 1
        assert listed_after["items"][0]["code"] == "102682614.IB"
        assert listed_after["total"] != listed_before["total"]
        assert "缓存刷新测试类别" not in (meta_before.get("facets", {}).get("categories") or [])
        assert "缓存刷新测试类别" in (listed_after.get("facets", {}).get("categories") or [])
        # Meta cache cleared on commit: re-read serves refreshed facets.
        meta_after = client.get("/api/observatory/meta", headers=headers).json()
        assert "缓存刷新测试类别" in (meta_after.get("facets", {}).get("categories") or [])
        assert meta_after["calendarBounds"] == meta_before["calendarBounds"]
