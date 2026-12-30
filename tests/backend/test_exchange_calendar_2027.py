"""2027 on-exchange trading (not clearing, retail, or interbank)."""
import json
import sqlite3
from contextlib import ExitStack, closing
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.app.db.bootstrap import bootstrap_cold_start
from backend.app.main import create_app
from scripts import build_golden_fixture as fixture

# Independent weekday-only transcription: the mutually matching notices are
# 上证函〔2026〕4229号 / 深证会〔2026〕492号 / 北证公告〔2026〕52号.
WEEKDAY_CLOSURES = set("""
01-01 02-05 02-08 02-09 02-10 02-11 02-12 04-05 05-03 05-04 05-05
06-09 09-15 10-01 10-04 10-05 10-06 10-07
""".split())
EXCHANGES = {"SH": "sse_2026-12-23", "SZ": "szse_2026-12-23", "BJ": "bse_2026-12-23"}
LEGACY = dict.fromkeys("01-04 01-05 01-06 04-06 06-11 06-14 09-13 09-14 10-08".split(), 0)
LEGACY["06-09"] = 1


def _days():
    return [date(2027, 1, 1) + timedelta(days=i) for i in range(365)]


def _oracle():
    return {d.isoformat(): int(d.weekday() < 5 and d.isoformat()[5:] not in WEEKDAY_CLOSURES)
            for d in _days()}


@pytest.mark.parametrize("market", EXCHANGES)
def test_exchange_notices_override_conflicting_shards(market):
    # Published shards are authoritative for historic dates, not for guessed
    # 2027 rows contradicted by the exchange's subsequent annual notice.
    opens = {m: {"2025-03-08", "2027-06-09", "2027-05-08"} for m in ("SH", "SZ", "IB")}
    closed = {m: {"2027-01-04", "2025-03-10"} for m in opens}
    opens, closed = fixture._extend_calendar(opens, closed)
    assert "2025-03-08" in opens[market] and "2025-03-10" in closed[market]
    assert "2027-05-08" in opens["IB"]
    oracle = _oracle()
    assert {day for day in opens[market] if day.startswith("2027-")} == {d for d, v in oracle.items() if v}
    assert {day for day in closed[market] if day.startswith("2027-")} == {d for d, v in oracle.items() if not v}
    assert {fixture._calendar_source(market, d) for d in oracle} == {EXCHANGES[market]}


@pytest.mark.parametrize("market", EXCHANGES)
def test_shipped_dates_and_provenance(market):
    data = json.loads(fixture.CALENDAR_PATH.read_text())["markets"][market]
    with closing(sqlite3.connect(f"{fixture.DB_PATH.as_uri()}?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT trade_date,is_open,source FROM market_calendar WHERE market=? AND trade_date LIKE '2027-%'",
                          (market,)).fetchall()
    assert (len(rows), sum(r[1] for r in rows)) == (365, 243)
    oracle = _oracle()
    assert {d: v for d, v, _ in rows} == oracle
    assert {s for _, _, s in rows} == {EXCHANGES[market]}
    for key, flag in [("open", 1), ("closed", 0)]:
        assert sorted(d for d in data[key] if d.startswith("2027-")) == sorted(d for d, v in oracle.items() if v == flag)


def _restore_legacy(db):
    db.executemany("UPDATE market_calendar SET is_open=?, source='fallback' WHERE market=? AND trade_date=?",
                   [(flag, m, f"2027-{day}") for m in EXCHANGES for day, flag in LEGACY.items()])


def _snapshot(db):
    return {(m, d): (flag, src) for m, d, flag, src in db.execute("SELECT * FROM market_calendar")}


def test_warm_start_preserves_custom_missing_unaffected_rows_and_is_idempotent(golden_db, caplog):
    with closing(sqlite3.connect(golden_db)) as db, db:
        _restore_legacy(db)
        db.execute("UPDATE market_calendar SET source='manual' WHERE market='SH' AND trade_date='2027-01-04'")
        db.execute("DELETE FROM market_calendar WHERE market='SZ' AND trade_date='2027-04-06'")
        db.execute("UPDATE market_calendar SET is_open=1 WHERE market='BJ' AND trade_date='2027-10-08'")
        before = _snapshot(db)
    expected = before.copy()
    for m in EXCHANGES:
        for d, old in LEGACY.items():
            key = (m, f"2027-{d}")
            if before.get(key) == (old, "fallback"):
                expected[key] = (1 - old, EXCHANGES[m])
    for _ in range(2):
        app = create_app(db_path=golden_db)
        try:
            with closing(sqlite3.connect(golden_db)) as db:
                assert _snapshot(db) == expected
        finally:
            app.state.on_shutdown()
    assert "SH" in caplog.text and "2027-01-04" in caplog.text


def test_warm_start_rolls_back_on_partial_exchange_failure(golden_db):
    with closing(sqlite3.connect(golden_db)) as db, db:
        _restore_legacy(db)
        # An old installation can still need the IB fix in the same startup.
        db.execute("UPDATE market_calendar SET is_open=0,source='fallback' WHERE market='IB' AND trade_date='2027-01-04'")
        before = _snapshot(db)
        db.execute("""CREATE TRIGGER stop_sz BEFORE UPDATE ON market_calendar
                   WHEN NEW.market='SZ' AND NEW.trade_date='2027-01-05'
                   BEGIN SELECT RAISE(ABORT, 'injected migration failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="injected migration failure"):
        create_app(db_path=golden_db)
    with closing(sqlite3.connect(golden_db)) as db:
        assert _snapshot(db) == before


@pytest.mark.parametrize("warm", [False, True], ids=["cold", "legacy"])
def test_estimate_offline_calendar_journey(warm, tmp_path):
    target = bootstrap_cold_start(tmp_path)
    markets = ("SH", "SZ", "BJ", "IB")
    with closing(sqlite3.connect(target)) as db, db:
        if warm:
            _restore_legacy(db)
        for m in markets:
            db.execute("""INSERT INTO bonds (bond_code,short_name,issuer,market,issue_date,maturity_date,extra_json,updated_at)
                       VALUES(?,?,?,?,'2026-01-01','2030-01-01',?,?)""",
                       (f"999999.{m}", "合成债", "合成主体", m, '{"list_date":"2026-01-05"}', "2026-12-23"))
    january = ["2027-01-04", "2027-01-05", "2027-01-06"]
    app = create_app(db_path=target, local_token="calendar-test")
    with ExitStack() as stack:
        stack.callback(app.state.on_shutdown)
        client = stack.enter_context(TestClient(app))
        for start, end, exchange_days, ib_days in (
            ("2027-01-04", "2027-01-06", january, january),
            ("2027-06-09", "2027-06-09", [], []),
            ("2027-05-08", "2027-05-08", [], ["2027-05-08"]),
        ):
            response = client.post("/api/import/estimate", headers={"X-Local-Token": "calendar-test"}, json={
                "bond_codes": [f"999999.{m}" for m in markets], "date_start": start, "date_end": end, "channel_mode": "DM_ONLY",
            })
            assert response.status_code == 200, response.text
            plans = response.json()["plans"]
            assert {p["market"]: p["dm_missing_dates"] for p in plans} == {
                m: ib_days if m == "IB" else exchange_days for m in markets
            }
    with closing(sqlite3.connect(target)) as db:
        assert db.execute("SELECT count(*) FROM import_plans").fetchone() == (0,)
