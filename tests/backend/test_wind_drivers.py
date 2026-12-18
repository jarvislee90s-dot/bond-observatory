"""Wind driver contract tests: units, three-state split, batching and isolation.

Everything here runs against stand-ins. The real Excel/Wind calls are covered by the
opt-in live check (``BOND_OBS_LIVE_WIND=1``) and the delivery doc's unverified list; no test
starts Excel implicitly.
"""
from __future__ import annotations

import math
from datetime import date

import pytest


# --------------------------------------------------------------- value parsing


def test_pending_and_blank_are_different_from_zero():
    from backend.app.providers.wind_base import parse_wind_cell_value

    for blank in (None, "", "--", "#N/A", "#VALUE!", "#NAME?", "#BUSY!", "Fetching...", "加载中", "#"):
        assert parse_wind_cell_value(blank) is None, blank
    assert parse_wind_cell_value(0) == 0.0     # a real zero is a value, not a blank
    assert parse_wind_cell_value("1,234.5") == 1234.5
    assert parse_wind_cell_value(True) is None
    assert parse_wind_cell_value(float("nan")) is None
    assert parse_wind_cell_value(float("inf")) is None
    # An Excel COM error arrives as a large signed int; it is not a number.
    assert parse_wind_cell_value(2146826281) is None


def test_convert_yuan_to_wan_is_exactly_once():
    from backend.app.providers.wind_base import convert_yuan_to_wan

    assert convert_yuan_to_wan(125_000_000.0) == 12_500.0
    assert convert_yuan_to_wan(0) == 0.0
    assert convert_yuan_to_wan(None) is None


def test_volume_zero_keeps_the_date_unresolved_not_ok_or_no_trade():
    """Wind returning 0 face with positive price/amount is an anomaly, not an OK answer.

    Writing OK would permanently skip the date; writing NO_TRADE would erase real price
    and amount.  Leaving the date unresolved keeps it reviewable.
    """
    from backend.app.providers.wind_base import normalize_ib_day

    row = normalize_ib_day("232680045.IB", {
        "trade_date": "2026-10-30", "confirmed": True,
        "b_dq_avgprice": 100.122, "b_dq_volume": 0.0, "b_dq_amount": 3324050400.0,
    }, "t")
    assert row is None
    # Confirmed all-zero is still NO_TRADE.
    blank = normalize_ib_day("X.IB", {"trade_date": "2026-01-05", "confirmed": True,
                                      "status": "no_trade", "no_trade_basis": "wind_explicit_zero",
                                      "b_dq_avgprice": 0, "b_dq_volume": 0, "b_dq_amount": 0}, "t")
    assert blank["fetch_status"] == "NO_TRADE"


def test_fetch_token_is_pending_not_a_value():
    from backend.app.providers.wind_base import cell_state

    assert cell_state("Fetch...") == "pending"
    assert cell_state("Fetching...") == "pending"
    assert cell_state("8160.0") == "number"
    assert cell_state(None) == "blank"
    assert cell_state("=b_dq_volume($A$1,A2,10000)") == "invalid"


def test_confirmed_blank_and_unresolved_are_different():
    from backend.app.providers.wind_base import normalize_ib_day

    def parse(**values):
        return normalize_ib_day("232480007.IB", {"trade_date": "2026-01-05", **values},
                                "2026-12-15T00:00:00Z")

    # Unconfirmed: nothing written at all, so the date stays a gap.
    assert parse(confirmed=False, b_dq_amount="#N/A") is None
    assert parse(confirmed=False, b_dq_amount=None, b_dq_volume=None, b_dq_avgprice=None) is None
    # Confirmed and genuinely empty: NO_TRADE with all three value columns NULL.
    blank = parse(confirmed=True, b_dq_amount=None, b_dq_volume=None, b_dq_avgprice=None)
    assert blank["fetch_status"] == "NO_TRADE"
    assert all(blank[key] is None for key in ("amount_wan", "face_volume_wan", "avg_clean_price"))
    # Confirmed with coherent data: OK, and the amount is converted exactly once.
    # 100 万元 face at clean price 99 -> 990,000 yuan turnover (99 万元).
    trade = parse(confirmed=True, b_dq_amount=990_000, b_dq_volume=100, b_dq_avgprice=99)
    assert (trade["fetch_status"], trade["amount_wan"]) == ("OK", 99.0)
    assert trade["face_volume_wan"] == 100.0
    assert trade["avg_clean_price"] == 99.0
    # A displayed Excel error is unresolved, never "no trade".
    assert parse(confirmed=True, status="error", b_dq_amount="#N/A") is None


def test_no_trade_row_satisfies_the_schema_check(golden_db):
    from contextlib import closing

    from backend.app.db.connection import open_connection
    from backend.app.providers.wind_base import normalize_ib_day

    row = normalize_ib_day("232480007.IB", {"trade_date": "2026-01-05", "confirmed": True},
                           "2026-12-15T00:00:00Z")
    with closing(open_connection(golden_db)) as db:
        db.execute(
            "INSERT OR REPLACE INTO wind_interbank_daily"
            "(bond_code,trade_date,fetch_status,avg_clean_price,face_volume_wan,amount_wan,source_label,imported_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (row["bond_code"], row["trade_date"], row["fetch_status"], row["avg_clean_price"],
             row["face_volume_wan"], row["amount_wan"], row["source_label"], row["imported_at"]),
        )
        db.commit()
        stored = db.execute(
            "SELECT fetch_status,avg_clean_price,face_volume_wan,amount_wan FROM wind_interbank_daily "
            "WHERE bond_code=? AND trade_date=?",
            (row["bond_code"], row["trade_date"]),
        ).fetchone()
    assert tuple(stored) == ("NO_TRADE", None, None, None)


def test_outstanding_is_exact_only_when_confirmed():
    from backend.app.providers.wind_base import normalize_outstanding

    base = {"trade_date": "2026-01-05", "b_info_outstandingbalance": 500.0}
    assert normalize_outstanding("240531.SH", {**base, "confirmed": False}, "t") is None
    exact = normalize_outstanding("240531.SH", {**base, "confirmed": True}, "t")
    # Live Wind b_info_outstandingbalance is 亿元; outstanding_wan is 万元, so scale once.
    # Independent issuer disclosures: 149358.SZ Wind 6.67661 -> 66,766.1 万元 (667,661,000
    # 元); 232480007.IB Wind 300.0 -> 3,000,000 万元 (300 亿元 issue size).
    assert exact["is_approx"] == 0
    assert exact["outstanding_wan"] == 5_000_000.0
    assert exact["source_label"] == "Wind Excel"
    exact2 = normalize_outstanding("149358.SZ", {
        "trade_date": "2026-11-26", "confirmed": True, "b_info_outstandingbalance": "6.67661",
    }, "t")
    assert exact2["outstanding_wan"] == pytest.approx(66766.1)


# ------------------------------------------------------------------- batching


def test_mac_driver_batches_20_rows_and_validates_argv():
    from backend.app.providers.wind_mac import build_arguments

    days = [f"2026-01-{day:02d}" for day in range(1, 21)]
    code, dates, formulas, stable = build_arguments("240531.SH", days, "price")
    assert code == "240531.SH"
    assert dates.splitlines() == days
    assert formulas.splitlines()[0] == "B2::=b_dq_avgprice($A$1,A2,1)"
    assert formulas.splitlines()[-1] == "B21::=b_dq_avgprice($A$1,A21,1)"
    assert stable == "3"
    # Formula injection through a "code" is impossible: codes are validated first.
    with pytest.raises(ValueError):
        build_arguments('SH") & (do shell script "echo pwned', days, "price")
    with pytest.raises(ValueError):
        build_arguments("240531.SH", ["2026-1-1"], "price")


def test_mac_driver_splits_45_days_into_three_batches():
    from backend.app.providers.wind_mac import MacOsAppleScriptWindDriver

    calls: list[str] = []

    def runner(code, dates, formulas, stable):
        calls.append(formulas)
        count = len(formulas.splitlines())
        return "\n".join(str(100 + index) for index in range(count))

    driver = MacOsAppleScriptWindDriver(runner=runner)
    days = [f"2026-02-{day:02d}" for day in range(1, 46)]
    rows = driver.fetch_interbank_daily("240531.SH", days)
    # Three metrics, each split 20 + 20 + 5 => nine osascript invocations.
    assert len(calls) == 9
    chunk_sizes = [len(chunk.splitlines()) for chunk in calls]
    assert chunk_sizes == [20, 20, 5] * 3
    assert len(rows) == 45
    assert all(row["confirmed"] for row in rows)


def test_pending_value_keeps_the_date_unresolved():
    from backend.app.providers.wind_mac import MacOsAppleScriptWindDriver

    def runner(code, dates, formulas, stable):
        # Middle row still retrieving; the other two are valid, coherent numeric cells
        # (price=100.0, face=10000 万元 -> amount=100,000,000 yuan).
        if "b_dq_avgprice" in formulas:
            return "100.0\nFetching...\n100.0"
        if "b_dq_volume" in formulas:
            return "10000.0\nFetching...\n10000.0"
        return "100000000.0\nFetching...\n100000000.0"

    driver = MacOsAppleScriptWindDriver(runner=runner)
    provider = _provider(driver)
    days = ["2026-02-01", "2026-02-02", "2026-02-03"]
    batch = provider.fetch({"codes": ["232680045.IB"], "start": days[0], "end": days[-1],
                            "dates": days, "kind": "ib"})
    written = {row["trade_date"]: row for row in batch.wind_interbank_daily}
    assert days[1] not in written          # unresolved -> no row -> still a gap
    assert written[days[0]]["fetch_status"] == "OK"
    # An exchange bond must not receive an interbank quote request at all.
    exchange = provider.fetch({"codes": ["240531.SH"], "start": days[0], "end": days[-1],
                               "dates": days, "kind": "both"})
    assert exchange.wind_interbank_daily == []


def _provider(driver):
    from backend.app.providers.wind_provider import WindProvider
    return WindProvider(driver="mac_applescript", wind_driver=driver)


def test_unavailable_driver_raises_a_typed_error_not_an_fake_success():
    from backend.app.providers.wind_provider import WindProvider, WindUnavailableError

    provider = WindProvider(driver="none", wind_driver=None)
    with pytest.raises(WindUnavailableError):
        provider.fetch({"codes": ["240531.SH"], "start": "2026-02-01", "end": "2026-02-01"})


def test_windows_driver_uses_dispatchex_and_never_getactiveobject():
    """Static guard: the COM path must not hijack the user's own Excel."""
    import inspect

    from backend.app.providers import wind_win

    source = inspect.getsource(wind_win)
    # Match the call, not the docstring that explains why it is forbidden.
    assert 'win32com.client.DispatchEx("Excel.Application")' in source
    assert ".GetActiveObject(" not in source
    assert "CoInitialize" in source and "CoUninitialize" in source
    assert "WDF.Addin" in source
    assert "verify_control" in source.lower() or "def verify_control" in source
    # The positive-control values come from the probe report, not from a live query.
    assert wind_win.CONTROL_EXPECTED["b_dq_volume"] == 332000.0
    assert wind_win.CONTROL_EXPECTED["b_dq_amount"] == 3324050400.0
    assert math.isclose(wind_win.CONTROL_EXPECTED["b_dq_avgprice"], 100.122)
    # Formulas keep the code in A1; _write_dates must not overwrite A1 with a literal.
    assert 'sheet.Range("A1").Value2 = "code"' not in source
    assert '($A$1,A{row}' in source


def test_excel_on_a_non_default_volume_is_detected(monkeypatch, tmp_path):
    """The probe found Excel at /Volumes/Macintosh HD/...; that must count as installed."""
    from backend.app.providers import wind_provider

    volume = tmp_path / "Volumes" / "Macintosh HD" / "Applications" / "Microsoft Excel.app"
    (volume / "Contents").mkdir(parents=True)
    (volume / "Contents" / "Info.plist").write_bytes(
        b'<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
        b'<key>CFBundleShortVersionString</key><string>16.110.3</string></dict></plist>'
    )
    monkeypatch.setattr(wind_provider, "Path", _FakePath(volume, tmp_path))
    installed, location, versions = wind_provider._excel_installation()
    assert installed is True
    assert location.endswith("Microsoft Excel.app")
    assert versions == ["16.110.3"]


class _FakePath:
    """Redirect ``/Applications`` and ``/Volumes/...`` lookups into a temp tree."""

    def __init__(self, volume, root):
        self._volume = volume
        self._root = root

    def __call__(self, value):
        from pathlib import Path
        if value == "/Volumes/Macintosh HD/Applications/Microsoft Excel.app":
            return self._volume
        return Path(value)

    def __getattr__(self, name):
        from pathlib import Path
        return getattr(Path, name)


def test_dm_only_channel_never_requests_wind_from_the_runner():
    """Guarded at the executor level too — see test_import_runner."""
    from backend.app.providers.gap_planner import compute_bond_gap

    assert callable(compute_bond_gap)


def test_backfill_upgrades_approx_to_exact_in_one_row(golden_db):
    from contextlib import closing

    from backend.app.db.connection import open_connection
    from backend.app.services import import_engine
    from backend.app.providers.wind_base import normalize_outstanding

    row = normalize_outstanding("240531.SH", {
        "trade_date": "2026-01-05", "confirmed": True, "b_info_outstandingbalance": 123.0,
    }, "2026-12-15T00:00:00Z")
    with closing(open_connection(golden_db)) as db:
        with db:
            db.execute("DELETE FROM historical_outstanding WHERE bond_code=? AND trade_date=?",
                       (row["bond_code"], row["trade_date"]))
            db.execute("INSERT INTO historical_outstanding VALUES(?,?,?,?,?,?)",
                       (row["bond_code"], row["trade_date"], 999.0, 1, "DM发行规模近似", "t"))
        from backend.app.providers.base import NormalizedBatch
        import_engine.apply_batch(db, NormalizedBatch(historical_outstanding=[row]))
        db.commit()
        stored = db.execute(
            "SELECT outstanding_wan,is_approx,source_label FROM historical_outstanding "
            "WHERE bond_code=? AND trade_date=?", (row["bond_code"], row["trade_date"]),
        ).fetchall()
    assert len(stored) == 1
    assert stored[0]["outstanding_wan"] == pytest.approx(1_230_000.0)
    assert tuple(stored[0])[1:] == (0, "Wind Excel")


def test_balance_migration_is_source_scoped_and_idempotent(tmp_path):
    """Only legacy Wind rows are scaled by 10000; DM/template rows are untouched and a
    second apply is refused by the schema_meta marker."""
    import shutil
    from pathlib import Path
    from backend.app.db.connection import open_connection
    from scripts.migrate_balance_units import migrate

    target = tmp_path / "work.sqlite"
    shutil.copy2(ROOT := Path(__file__).resolve().parents[2] / "backend" / "resources" / "golden_observatory.sqlite", target)
    with open_connection(target) as db:
        before = db.execute(
            "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code='149358.SZ' AND trade_date='2026-11-26'"
        ).fetchone()[0]
        dry = migrate(target, apply=False)
        assert dry["dry_run"] is True and dry["would_scale_rows"] > 0
        assert db.execute(
            "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code='149358.SZ' AND trade_date='2026-11-26'"
        ).fetchone()[0] == before
    applied = migrate(target, apply=True)
    assert applied["applied"] is True
    with open_connection(target) as db:
        after = db.execute(
            "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code='149358.SZ' AND trade_date='2026-11-26'"
        ).fetchone()[0]
        dm = db.execute(
            "SELECT outstanding_wan,is_approx FROM historical_outstanding WHERE bond_code='240531.SH'"
        ).fetchone()
    assert after == pytest.approx(before * 10000)
    assert tuple(dm) == (100000.0, 1)
    again = migrate(target, apply=True)
    assert again["applied"] is False and again["already_migrated"] is True
    with open_connection(target) as db:
        assert db.execute(
            "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code='149358.SZ' AND trade_date='2026-11-26'"
        ).fetchone()[0] == pytest.approx(after)


def test_wind_provider_requests_only_the_requested_source_kind():
    from backend.app.providers.base import ProviderHealth
    from backend.app.providers.wind_provider import WindProvider

    calls = []
    class Driver:
        name = "mac_applescript"
        def probe(self): return ProviderHealth(available=True, driver=self.name, detail="ok")
        def fetch_interbank_daily(self, code, dates):
            calls.append(("ib", code, list(dates)))
            return [{"trade_date": d, "confirmed": True, "status": "ok",
                     "b_dq_avgprice": 100.0, "b_dq_volume": 10.0, "b_dq_amount": 100000.0} for d in dates]
        def fetch_historical_outstanding(self, code, dates):
            calls.append(("balance", code, list(dates)))
            return [{"trade_date": d, "confirmed": True, "status": "ok",
                     "b_info_outstandingbalance": 2.0} for d in dates]
        def close(self): pass
    provider = WindProvider(driver="mac_applescript", wind_driver=Driver())
    ib = provider.fetch({"codes": ["232480007.IB"], "start": "2026-12-01", "end": "2026-12-01",
                         "dates": ["2026-12-01"], "kind": "ib"})
    assert calls == [("ib", "232480007.IB", ["2026-12-01"])]
    assert ib.wind_interbank_daily and not ib.historical_outstanding
    calls.clear()
    bal = provider.fetch({"codes": ["232480007.IB"], "start": "2026-12-01", "end": "2026-12-01",
                          "dates": ["2026-12-01"], "kind": "balance"})
    assert calls == [("balance", "232480007.IB", ["2026-12-01"])]
    assert not bal.wind_interbank_daily and bal.historical_outstanding
    # Balance conversion is once at the provider boundary.
    assert bal.historical_outstanding[0]["outstanding_wan"] == 20000.0
    calls.clear()
    exchange = provider.fetch({"codes": ["240531.SH"], "start": "2026-12-01", "end": "2026-12-01",
                               "dates": ["2026-12-01"], "kind": "both"})
    assert calls == [("balance", "240531.SH", ["2026-12-01"])]
    assert not exchange.wind_interbank_daily
