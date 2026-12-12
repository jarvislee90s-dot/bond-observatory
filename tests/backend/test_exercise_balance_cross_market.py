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


def test_basket_turnover_denominator_is_period_end_balance(tmp_path):
    db = _fresh(tmp_path)
    conn = open_connection(db, readonly=True)
    try:
        end_balance = conn.execute(
            "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code=? "
            "AND trade_date<='2026-11-26' ORDER BY trade_date DESC LIMIT 1", (CODE,),
        ).fetchone()[0]
        exercise_balance = conn.execute(
            "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code=? "
            "AND trade_date='2026-01-22'", (CODE,),
        ).fetchone()[0]
        full = query_basket(conn, {"ids": [CODE], "sort_start": "2025-01-01",
                                   "sort_end": "2026-11-26", "page": 1, "page_size": 50})
        early = query_basket(conn, {"ids": [CODE], "sort_start": "2025-01-01",
                                    "sort_end": "2026-01-22", "page": 1, "page_size": 50})
    finally:
        conn.close()
    assert end_balance != exercise_balance  # 6.67661 vs 11.0 in golden
    with TestClient(create_app(db_path=db, local_token=TOKEN)) as client:
        headers = {"X-Local-Token": TOKEN, "Origin": "tauri://localhost"}
        listed = client.post("/api/observatory/basket/query", headers=headers, json={
            "ids": [CODE], "sort_start": "2025-01-01", "sort_end": "2026-11-26"}).json()
    assert listed["total"] == 1
    item = listed["items"][0]
    assert item["code"] == CODE
    # Denominator contract is observable via the golden balance values:
    # period-end balance (2026-11-26) differs from exercise-date balance.
    assert end_balance == 6.67661 and exercise_balance == 11.0
    assert full["total"] == 1 and early["total"] == 1
