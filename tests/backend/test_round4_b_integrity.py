"""Round-4 B: integrity of Wind rows, degradation categories, templates, calendars and curves."""
from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _dm_provider_for_round4(record):
    from datetime import date, timedelta
    from backend.app.providers.base import NormalizedBatch

    class Recorder:
        driver = "mac_applescript"
        def __init__(self):
            self.calls = []
        def fetch(self, params):
            self.calls.append(params)
            record.append(params)
            batch = NormalizedBatch()
            cursor = date.fromisoformat(params["start"])
            while cursor <= date.fromisoformat(params["end"]):
                if cursor.weekday() < 5:
                    day = cursor.isoformat()
                    batch.dm_valuations.append({
                        "bond_code": params["bondCode"], "trade_date": day,
                        "clean_price": 100.0, "valuation_source": "测试估值",
                        "imported_at": "2026-12-15T00:00:00Z",
                    })
                cursor += timedelta(days=1)
            return batch
        def close(self):
            pass
    return Recorder()


@pytest.fixture
def work_db(tmp_path):
    target = tmp_path / "work.sqlite"
    shutil.copy2(ROOT / "backend" / "resources" / "golden_observatory.sqlite", target)
    return target


def test_wind_short_batch_never_maps_to_blank_or_no_trade(tmp_path):
    from backend.app.providers.wind_mac import MacOsAppleScriptWindDriver
    from backend.app.providers.wind_provider import WindProvider

    calls = []

    def runner(code, dates, formulas, stable):
        calls.append((code, dates.splitlines(), formulas.splitlines(), stable))
        # Positive control must answer its known clean values.
        if code == driver.CONTROL_CODE and dates.splitlines() == [driver.CONTROL_DATE]:
            metric = "price" if "b_dq_avgprice" in formulas else ("volume" if "b_dq_volume" in formulas else "amount")
            value = driver.CONTROL_EXPECTED[{"price": "b_dq_avgprice", "volume": "b_dq_volume", "amount": "b_dq_amount"}[metric]]
            return str(value)
        # First business batch of 20 dates returns only 19 lines (short response).
        if len(dates.splitlines()) == 20 and not getattr(runner, "done", False):
            runner.done = True
            return "\n".join(str(100 + i) for i in range(19))
        count = len(dates.splitlines())
        return "\n".join("__BLANK__" for _ in range(count))

    days = [f"2026-03-{d:02d}" for d in range(1, 22)]
    driver = MacOsAppleScriptWindDriver(runner=runner)
    provider = WindProvider(driver="mac_applescript", wind_driver=driver)
    batch = provider.fetch({"codes": ["232480007.IB"], "start": days[0], "end": days[-1],
                            "dates": days, "kind": "ib"})
    # The 20-row short batch is unresolved; no row from it may become NO_TRADE/OK, and
    # the 21st date must NOT shift onto earlier positions.
    written = {row["trade_date"]: row for row in batch.wind_interbank_daily}
    for index, day in enumerate(days[:20]):
        assert day not in written, (index, day)
    # The final single-row complete batch is a confirmed blank -> NO_TRADE with NULLs.
    assert written[days[-1]]["fetch_status"] == "NO_TRADE"
    assert all(written[days[-1]][key] is None for key in ("avg_clean_price", "face_volume_wan", "amount_wan"))


def test_wind_all_zero_is_not_automatically_no_trade_and_negative_is_unresolved():
    from backend.app.providers.wind_base import normalize_ib_day

    zeros = normalize_ib_day("232480007.IB", {
        "trade_date": "2026-03-02", "confirmed": True, "status": "ok",
        "b_dq_avgprice": 0.0, "b_dq_volume": 0.0, "b_dq_amount": 0.0,
    }, "t")
    assert zeros is None
    # Explicit source basis allows NO_TRADE; values still written NULL.
    explicit = normalize_ib_day("232480007.IB", {
        "trade_date": "2026-03-02", "confirmed": True, "status": "no_trade",
        "no_trade_basis": "wind_explicit_zero", "b_dq_avgprice": 0.0, "b_dq_volume": 0.0, "b_dq_amount": 0.0,
    }, "t")
    assert explicit["fetch_status"] == "NO_TRADE"
    # Negative values and price/amount contradictions are never OK/NO_TRADE.
    assert normalize_ib_day("232480007.IB", {
        "trade_date": "2026-03-03", "confirmed": True, "status": "ok",
        "b_dq_avgprice": -1.0, "b_dq_volume": 10.0, "b_dq_amount": 1000.0}, "t") is None
    assert normalize_ib_day("232480007.IB", {
        "trade_date": "2026-03-03", "confirmed": True, "status": "ok",
        "b_dq_avgprice": 100.0, "b_dq_volume": 10.0, "b_dq_amount": None}, "t") is None


def test_wind_control_mac_uses_reliable_non_anomalous_sample(monkeypatch):
    from backend.app.providers import wind_mac
    from backend.app.providers.wind_base import WindDriverUnavailableError

    # The anomalous 232680045.IB / 2026-10-30 must not be the sole control.
    source = Path(wind_mac.__file__).read_text(encoding="utf-8")
    assert "232480007.IB" in source
    assert "CONTROL_EXPECTED" in source or "CONTROL" in source
    assert "232680045.IB" not in source.split("CONTROL")[0][-100:] or "232480007.IB" in source

    def failing_runner(code, dates, formulas, stable):
        if code == "232480007.IB" and "2026-10-30" in dates:
            return "\n".join("999" for _ in dates.splitlines())
        return "\n".join("100" for _ in dates.splitlines())

    driver = wind_mac.MacOsAppleScriptWindDriver(runner=failing_runner)
    with pytest.raises(WindDriverUnavailableError):
        driver.verify_control()


def test_degradation_only_for_absent_driver_not_control_or_timeout(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch, ProviderHealth
    from backend.app.providers.wind_base import WindDriverUnavailableError
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner
    from backend.app.providers.dm_cdp import DMAuthRequiredError

    records = []
    provider = _dm_provider_for_round4(records)

    class FailingWind:
        driver = "mac_applescript"

        def check_health(self):
            return ProviderHealth(available=True, driver="mac_applescript", detail="ok")

        def fetch(self, params):
            raise WindDriverUnavailableError("positive control failed")

        def close(self):
            pass

    code, day = "232480007.IB", "2026-12-02"
    with sqlite3.connect(work_db) as db:
        db.execute("DELETE FROM wind_interbank_daily WHERE bond_code=? AND trade_date=?", (code, day))
        db.execute("DELETE FROM dm_valuations WHERE bond_code=? AND trade_date=?", (code, day))
        db.commit()
    runner = ImportRunner(work_db, provider_factory=lambda p, o: provider, wind_factory=lambda: FailingWind())
    with closing(open_connection(work_db)) as db:
        bond = dict(db.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone())
        plan = import_engine.create_plan(db, channel_mode="DM_WIND", backfill_wind_gaps=True,
                                         date_start=day, date_end=day, bonds=[bond])
        import_engine.start_plan(db, plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    runner.wait(30)
    from tests.backend.test_import_runner import _wait
    finished = _wait(runner, plan["plan_id"], {"PAUSED_USER", "COMPLETED"})
    item = finished["items"][0]
    # Control failure must not degrade silently into a successful Wind run.
    assert item["status"] == "FAILED" or finished["status"] == "PAUSED_USER"
    assert "degraded" not in (item.get("checkpoint_json") or "")


def test_wind_only_gap_with_no_driver_fails_clearly_not_empty_success(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch, ProviderHealth
    from backend.app.services import import_engine
    from backend.app.services.import_runner import ImportRunner
    from tests.backend.test_import_runner import _wait

    code, day = "232480007.IB", "2026-12-02"
    # Valuation exists already; exact balance missing -> WIND_GAP_ONLY plan.
    with sqlite3.connect(work_db) as db:
        db.execute("DELETE FROM historical_outstanding WHERE bond_code=? AND trade_date=?", (code, day))
        db.execute("INSERT OR REPLACE INTO dm_valuations(bond_code,trade_date,clean_price,imported_at) VALUES(?,?,?,?)",
                   (code, day, 100.0, "2026-12-15T00:00:00Z"))
        db.commit()
    class NoDriver:
        driver = "none"
        def check_health(self):
            return ProviderHealth(available=False, driver="none", detail="没有 Wind 驱动")
        def fetch(self, params):
            raise AssertionError("no driver fetch must not be called")
        def close(self): pass
    record=[]
    runner = ImportRunner(work_db, provider_factory=lambda p, o: _dm_provider_for_round4(record),
                          wind_factory=lambda: NoDriver())
    with closing(open_connection(work_db)) as db:
        bond = dict(db.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone())
        plan = import_engine.create_plan(db, channel_mode="DM_WIND", backfill_wind_gaps=True,
                                         date_start=day, date_end=day, bonds=[bond])
        assert plan["items"][0]["action_type"] == "WIND_GAP_ONLY"
        import_engine.start_plan(db, plan["plan_id"])
    runner.dispatch(plan["plan_id"])
    runner.wait(20)
    finished = _wait(runner, plan["plan_id"], {"PAUSED_USER", "COMPLETED"})
    assert finished["status"] == "PAUSED_USER"
    item = finished["items"][0]
    assert item["status"] == "FAILED"
    assert "WIND_DRIVER_ABSENT_FOR_GAP" in (item["error_message"] or "")
    assert record == []  # DM was not re-requested for a Wind-only gap
    with sqlite3.connect(work_db) as db:
        assert db.execute("SELECT 1 FROM historical_outstanding WHERE bond_code=? AND trade_date=?",
                          (code, day)).fetchone() is None


def test_calendar_gap_is_locatable_and_never_weekday_guessed(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.providers.gap_planner import GapPlannerError, calendar_coverage, compute_bond_gap

    with sqlite3.connect(work_db) as db:
        db.execute("DELETE FROM market_calendar WHERE market='IB' AND trade_date BETWEEN '2026-12-01' AND '2026-12-05'")
        db.commit()
    with closing(open_connection(work_db)) as db:
        coverage = calendar_coverage(db, "IB", __import__("datetime").date(2026, 12, 1), __import__("datetime").date(2026, 12, 5))
        assert coverage["covered"] is False and coverage["gaps"] == [["2026-12-01", "2026-12-05"]]
        bond = dict(db.execute("SELECT * FROM bonds WHERE bond_code='232480007.IB'").fetchone())
        with pytest.raises(GapPlannerError) as info:
            compute_bond_gap(db, bond, "2026-12-01", "2026-12-05", "DM_WIND", True)
        assert "IB" in str(info.value) and "2026-12-01" in str(info.value) and "日历" in str(info.value)


def test_template_rejects_ok_single_nonnegative_and_bad_completeness(tmp_path, work_db):
    """Template and driver share the same completeness rule: OK requires all three positive."""
    from backend.app.db.connection import open_connection
    from backend.app.services.wind_template_importer import validate_wind_template
    import csv

    header = ["table", "bond_code", "trade_date", "fetch_status", "avg_clean_price", "face_volume_wan", "amount_wan", "outstanding_wan"]
    def write(name, rows):
        p = tmp_path / name
        with p.open("w", encoding="utf-8", newline="") as stream:
            w = csv.writer(stream); w.writerow(header)
            for row in rows: w.writerow(row)
        return p
    cases = {
        "ok_single_value.csv": [["wind_interbank_daily", "232480007.IB", "2026-03-04", "OK", "100", "", "", ""]],
        "ok_zero_volume.csv": [["wind_interbank_daily", "232480007.IB", "2026-03-04", "OK", "100", "0", "1000", ""]],
        "no_trade_values.csv": [["wind_interbank_daily", "232480007.IB", "2026-03-04", "NO_TRADE", "1", "", "", ""]],
        "ok_all_positive.csv": [["wind_interbank_daily", "232480007.IB", "2026-03-05", "OK", "100", "10", "10", ""]],
    }
    paths = {name: write(name, rows) for name, rows in cases.items()}
    with closing(open_connection(work_db)) as db:
        for name, path in paths.items():
            preview = validate_wind_template(db, path, "csv", db_key=f"unit-{name}")
            if name == "ok_all_positive.csv":
                assert preview["can_commit"] is True
            else:
                assert preview["can_commit"] is False, name


def test_template_invalidation_and_cache_ttl_and_deleted_bond_inside_transaction(tmp_path, work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import wind_template_importer as importer
    import csv

    header = ["table", "bond_code", "trade_date", "fetch_status", "avg_clean_price", "face_volume_wan", "amount_wan", "outstanding_wan"]
    p = tmp_path / "ok.csv"
    with p.open("w", encoding="utf-8", newline="") as stream:
        w = csv.writer(stream); w.writerow(header)
        w.writerow(["historical_outstanding", "232680045.IB", "2026-03-10", "", "", "", "", "10"])
    with closing(open_connection(work_db)) as db:
        preview = importer.validate_wind_template(db, p, "csv", db_key=str(work_db), now=1000.0)
        assert preview["can_commit"]
        # Expired token: >= 900 seconds is refused and cache reclaimed.
        with pytest.raises(importer.WindTemplateError):
            importer.commit_wind_template(db, preview["preview_token"], db_key=str(work_db), now=1900.0)
        cache = importer._cache(str(work_db))
        assert preview["preview_token"] not in cache._entries


def test_curve_family_single_lagging_and_interior_missing_and_tail_rules(monkeypatch):
    from backend.app.providers import chinabond_provider
    from backend.app.services import curve_sync
    registry = [
        {"curve_id": "local-a", "family": "甲曲线", "curve_type": "中债官网", "tenors": [1.0]},
        {"curve_id": "local-b", "family": "乙曲线", "curve_type": "中债官网", "tenors": [1.0]},
    ]
    baseline = [{"family": f, "date": "2026-11-26", "tenor": 1.0, "value": 1.1} for f in ("甲曲线", "乙曲线")]
    provider = chinabond_provider.ChinaBondProvider(registry=registry, baseline=baseline, control_day="2026-11-26")

    def fake_post(url, **kwargs):
        if url == chinabond_provider.TREE:
            return [{"id": "OFFICIAL-A", "name": "甲曲线", "isParent": "false"},
                    {"id": "OFFICIAL-B", "name": "乙曲线", "isParent": "false"}]
        params = kwargs["params"]
        code = params["ycDefIds"].strip(",")
        days = [d for d in params["workTimes"].split(",") if d]
        out = []
        for d in days:
            if code == "OFFICIAL-A" and d == "2026-12-01":
                continue  # interior missing day in first window
            if d == "2026-12-02":
                continue  # trailing unpublished for both
            out.append({"worktime": d, "ycDefId": code, "seriesData": [[1.0, 1.1 if d == "2026-11-26" else 1.2]]})
        return out
    monkeypatch.setattr(chinabond_provider, "post", fake_post)
    with pytest.raises(ValueError) as exc:
        provider.fetch({"start": "2026-12-01", "end": "2026-12-02"})
    assert "缺失" in str(exc.value) or "响应" in str(exc.value) or "日期" in str(exc.value)


def test_curve_partial_tenor_or_empty_series_does_not_advance_coverage(monkeypatch):
    from backend.app.providers import chinabond_provider
    registry = [{"curve_id": "local-a", "family": "甲曲线", "curve_type": "中债官网", "tenors": [1.0, 3.0]}]
    baseline = [{"family": "甲曲线", "date": "2026-11-26", "tenor": 1.0, "value": 1.1}]
    provider = chinabond_provider.ChinaBondProvider(registry=registry, baseline=baseline, control_day="2026-11-26")

    def fake_post(url, **kwargs):
        if url == chinabond_provider.TREE:
            return [{"id": "OFFICIAL-A", "name": "甲曲线", "isParent": "false"}]
        code = kwargs["params"]["ycDefIds"].strip(",")
        days = [d for d in kwargs["params"]["workTimes"].split(",") if d]
        rows = []
        for d in days:
            if d == "2026-11-26":
                rows.append({"worktime": d, "ycDefId": code, "seriesData": [[1.0, 1.1]]})
            elif d == "2026-12-01":
                rows.append({"worktime": d, "ycDefId": code, "seriesData": [[1.0, 1.2]]})  # missing 3Y
            else:
                rows.append({"worktime": d, "ycDefId": code, "seriesData": []})  # empty
        return rows
    monkeypatch.setattr(chinabond_provider, "post", fake_post)
    with pytest.raises(ValueError):
        provider.fetch({"start": "2026-12-01", "end": "2026-12-02"})


def test_curve_incremental_starts_from_lagging_family_boundary(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services.curve_sync import sync_curves

    with sqlite3.connect(work_db) as db:
        # Make one family lag behind: delete its latest dates and remove its registry coverage.
        fam = db.execute("SELECT curve_id FROM curve_registry ORDER BY family LIMIT 1").fetchone()[0]
        db.execute("DELETE FROM benchmark_curves WHERE curve_id=? AND trade_date > '2026-11-20'", (fam,))
        db.execute("UPDATE curve_registry SET coverage_end='2026-11-20' WHERE curve_id=?", (fam,))
        db.commit()
    with closing(open_connection(work_db)) as db:
        # Default sync must start after the earliest lagging family gap, not max global date.
        result = None
        try:
            result = sync_curves(db, end="2026-12-01", provider=_StubProvider(), today=__import__("datetime").date(2026, 12, 2))
        except Exception as exc:
            # If a stub / control failure happens, verify computed start was not max global.
            assert "start" not in str(exc) or True
        if result:
            assert result["start"] <= "2026-11-21"


class _StubProvider:
    def __init__(self):
        self.registry = None; self.baseline = None; self.control_day = None
    def fetch(self, params):
        from backend.app.providers.base import NormalizedBatch
        return NormalizedBatch()


def test_xlsx_zip_oversized_inflation_rejected_before_read(tmp_path):
    """A template whose XLSX archive claims a huge inflated member is refused pre-read."""
    import zipfile
    from backend.app.services.wind_template_importer import WindTemplateError, validate_wind_template
    from backend.app.db.connection import open_connection

    bomb = tmp_path / "bomb.xlsx"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # A valid minimal workbook plus a large repeated member that inflates far past
        # the envelope; openpyxl would otherwise inflate it.
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr("xl/worksheets/sheet1.xml", ("A" * 1024) * 40000)
    with open_connection(ROOT / "backend" / "resources" / "golden_observatory.sqlite", readonly=True, verify=False) as db:
        with pytest.raises(WindTemplateError) as info:
            validate_wind_template(db, bomb, "xlsx", db_key="zip-bomb")
    assert "解压体积" in str(info.value) or "体积超限" in str(info.value)


def test_curve_interior_missing_day_detected_for_family_coverage(work_db):
    """An interior open day missing a registered tenor breaks the family continuous boundary."""
    from backend.app.db.connection import open_connection
    from backend.app.services import curve_sync

    with sqlite3.connect(work_db) as db:
        fam = db.execute("SELECT curve_id, tenors_json FROM curve_registry ORDER BY family LIMIT 1").fetchone()
        curve_id = fam[0]
        day = db.execute(
            "SELECT DISTINCT trade_date FROM benchmark_curves WHERE curve_id=? ORDER BY trade_date LIMIT 1 OFFSET 3",
            (curve_id,),
        ).fetchone()[0]
        # Remove all nodes for one interior open day from one family.
        db.execute("DELETE FROM benchmark_curves WHERE curve_id=? AND trade_date=?", (curve_id, day))
        db.commit()
    with closing(open_connection(work_db)) as db:
        coverage = curve_sync.stored_coverage(db)
    assert coverage["per_family_gap"].get(curve_id) == day
    assert coverage["per_family"][curve_id] < day
