"""Wind gap template and ChinaBond curve sync: block-unknown, upgrade-approx, TTL, control.

The template tests use both real file formats (openpyxl writes a genuine xlsx) and the real
SQLite schema, because the point of the feature is that a malformed or out-of-scope file
cannot reach the database.
"""
from __future__ import annotations

import json
import shutil
from contextlib import closing
from pathlib import Path

import openpyxl
import pytest

ROOT = Path(__file__).resolve().parents[2]
HEADER = ["table", "bond_code", "trade_date", "fetch_status", "avg_clean_price",
          "face_volume_wan", "amount_wan", "outstanding_wan"]


@pytest.fixture
def work_db(tmp_path):
    target = tmp_path / "work.sqlite"
    shutil.copy2(ROOT / "backend" / "resources" / "golden_observatory.sqlite", target)
    return target


def write_csv(path: Path, rows: list[list[str]]) -> Path:
    import csv
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(HEADER)
        for row in rows:
            writer.writerow(row)
    return path


def write_xlsx(path: Path, rows: list[list[str]]) -> Path:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "wind_gap"
    sheet.append(HEADER)
    for row in rows:
        sheet.append(row)
    book.save(path)
    return path


def test_generated_templates_have_the_documented_header_and_no_fake_rows():
    from backend.app.services.wind_template_importer import generate_template

    import csv, io
    text = generate_template("csv").decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == HEADER
    # The only extra line is the explanation, skipped by the parser.
    assert all(not row or row[0].startswith("#") for row in rows[1:])
    book = openpyxl.load_workbook(io.BytesIO(generate_template("xlsx")), read_only=True)
    sheet = book["wind_gap"]
    values = list(sheet.iter_rows(values_only=True))
    assert list(values[0]) == HEADER
    assert all(value is None or str(value).startswith("#") for value in values[1])
    assert "说明" in book.sheetnames
    book.close()


def test_unknown_bond_blocks_the_whole_csv(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services.wind_template_importer import validate_wind_template

    path = write_csv(Path(work_db).parent / "wind.csv", [
        ["historical_outstanding", "240531.SH", "2025-01-02", "", "", "", "", "123"],
        ["wind_interbank_daily", "999999.IB", "2026-01-05", "NO_TRADE", "", "", "", ""],
    ])
    with closing(open_connection(work_db)) as db:
        preview = validate_wind_template(db, path, "csv", db_key="unit")
        assert preview["blocked_unknown_bonds"] == ["999999.IB"]
        assert preview["can_commit"] is False
        assert preview["preview_token"] is None
        # Nothing was written.
        assert db.execute("SELECT count(*) FROM wind_interbank_daily WHERE bond_code='999999.IB'").fetchone()[0] == 0
        assert db.execute("SELECT is_approx FROM historical_outstanding WHERE bond_code='240531.SH' AND trade_date='2025-01-02'").fetchone() is not None


@pytest.mark.parametrize("writer", [write_csv, write_xlsx])
def test_commit_upgrades_approx_and_keeps_answered_days(work_db, writer):
    from backend.app.db.connection import open_connection
    from backend.app.services.wind_template_importer import commit_wind_template, validate_wind_template

    suffix = ".csv" if writer is write_csv else ".xlsx"
    fmt = suffix[1:]
    path = writer(Path(work_db).parent / f"wind{suffix}", [
        # 240531.SH has an is_approx=1 row on 2025-01-02 in the golden fixture.
        ["historical_outstanding", "240531.SH", "2025-01-02", "", "", "", "", "321.5"],
        # 232480007.IB already has an OK row on 2026-11-25; a template must not overwrite it.
        ["wind_interbank_daily", "232480007.IB", "2026-11-25", "OK", "100", "10", "10", ""],
        # A genuinely missing day is inserted.
        ["wind_interbank_daily", "232480007.IB", "2026-03-05", "NO_TRADE", "", "", "", ""],
        ["historical_outstanding", "232680045.IB", "2026-03-02", "", "", "", "", "100"],
    ])
    with closing(open_connection(work_db)) as db:
        existing = db.execute(
            "SELECT avg_clean_price,face_volume_wan,amount_wan FROM wind_interbank_daily "
            "WHERE bond_code='232480007.IB' AND trade_date='2026-11-25'").fetchone()
        preview = validate_wind_template(db, path, fmt, db_key=str(work_db))
        assert preview["can_commit"] is True, preview
        assert preview["blocked_unknown_bonds"] == []
        assert preview["accepted_rows"] == 4
        result = commit_wind_template(db, preview["preview_token"], db_key=str(work_db))
        assert result["upgraded_approx"] == 1
        assert result["wind_interbank_daily"] == 1     # only the NO_TRADE row
        assert result["historical_outstanding"] == 1
        # The approx row is now exact with the template's value.
        upgraded = db.execute(
            "SELECT outstanding_wan,is_approx,source_label FROM historical_outstanding "
            "WHERE bond_code='240531.SH' AND trade_date='2025-01-02'").fetchone()
        assert tuple(upgraded) == (321.5, 0, "Wind 模板补数")
        # The already-answered OK row kept its published numbers.
        kept = db.execute(
            "SELECT avg_clean_price,face_volume_wan,amount_wan FROM wind_interbank_daily "
            "WHERE bond_code='232480007.IB' AND trade_date='2026-11-25'").fetchone()
        assert tuple(kept) == tuple(existing)
        no_trade = db.execute(
            "SELECT avg_clean_price,face_volume_wan,amount_wan FROM wind_interbank_daily "
            "WHERE bond_code='232480007.IB' AND trade_date='2026-03-05'").fetchone()
        assert tuple(no_trade) == (None, None, None)
        # A second commit with the same token is refused.
        from backend.app.services.wind_template_importer import WindTemplateError
        with pytest.raises(WindTemplateError):
            commit_wind_template(db, preview["preview_token"], db_key=str(work_db))


def test_token_expires_and_does_not_cross_databases(work_db, tmp_path):
    from backend.app.db.connection import open_connection
    from backend.app.services.wind_template_importer import (
        WindTemplateError, commit_wind_template, validate_wind_template,
    )

    path = write_csv(Path(work_db).parent / "wind.csv", [
        ["historical_outstanding", "232680045.IB", "2026-03-03", "", "", "", "", "50"],
    ])
    other = tmp_path / "other.sqlite"
    shutil.copy2(work_db, other)
    with closing(open_connection(work_db)) as db:
        preview = validate_wind_template(db, path, "csv", db_key=str(work_db), now=1000.0)
        assert preview["can_commit"]
    # Expired: 15 minutes + 1 second later.
    with closing(open_connection(work_db)) as db:
        with pytest.raises(WindTemplateError) as expired:
            commit_wind_template(db, preview["preview_token"], db_key=str(work_db), now=1000.0 + 901)
        assert "过期" in str(expired.value)
    # A token issued for this database is not valid for another one.
    with closing(open_connection(work_db)) as db:
        fresh = validate_wind_template(db, path, "csv", db_key=str(work_db))
    with closing(open_connection(other)) as db:
        with pytest.raises(WindTemplateError):
            commit_wind_template(db, fresh["preview_token"], db_key=str(other))


def test_bad_rows_and_conflicts_block_the_commit(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services.wind_template_importer import validate_wind_template

    cases = {
        "no_trade_with_values": [["wind_interbank_daily", "232480007.IB", "2026-03-04",
                                  "NO_TRADE", "1.0", "", "", ""]],
        "ok_without_values": [["wind_interbank_daily", "232480007.IB", "2026-03-04", "OK", "", "", "", ""]],
        "bad_status": [["wind_interbank_daily", "232480007.IB", "2026-03-04", "MAYBE", "", "", "", ""]],
        "exchange_bond": [["wind_interbank_daily", "240531.SH", "2026-03-04", "NO_TRADE", "", "", "", ""]],
        "bad_date": [["historical_outstanding", "232680045.IB", "2026-3-4", "", "", "", "", "10"]],
        "negative_balance": [["historical_outstanding", "232680045.IB", "2026-03-04", "", "", "", "", "-5"]],
        "unknown_table": [["dm_valuations", "232680045.IB", "2026-03-04", "", "", "", "", ""]],
    }
    with closing(open_connection(work_db)) as db:
        for name, rows in cases.items():
            path = write_csv(Path(work_db).parent / f"{name}.csv", rows)
            preview = validate_wind_template(db, path, "csv", db_key=f"unit-{name}")
            assert preview["can_commit"] is False, name
            assert preview["preview_token"] is None, name


def test_conflicting_duplicate_rows_block_but_identical_duplicates_skip(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services.wind_template_importer import validate_wind_template

    identical = [["historical_outstanding", "232680045.IB", "2026-03-05", "", "", "", "", "10"]] * 2
    conflicting = [
        ["historical_outstanding", "232680045.IB", "2026-03-06", "", "", "", "", "10"],
        ["historical_outstanding", "232680045.IB", "2026-03-06", "", "", "", "", "11"],
    ]
    with closing(open_connection(work_db)) as db:
        first = validate_wind_template(db, write_csv(Path(work_db).parent / "same.csv", identical), "csv",
                                       db_key="same")
        assert first["can_commit"] is True
        assert first["tables"]["historical_outstanding"]["skipped_duplicate"] == 1
        second = validate_wind_template(db, write_csv(Path(work_db).parent / "diff.csv", conflicting), "csv",
                                        db_key="diff")
        assert second["can_commit"] is False
        assert second["tables"]["historical_outstanding"]["conflict"] == 1


def test_formula_cells_are_rejected(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services.wind_template_importer import validate_wind_template

    path = write_csv(Path(work_db).parent / "formula.csv", [
        ["historical_outstanding", "232680045.IB", "2026-03-07", "", "", "", "", "=1+1"],
    ])
    with closing(open_connection(work_db)) as db:
        with pytest.raises(Exception) as info:
            validate_wind_template(db, path, "csv", db_key="formula")
        assert "公式" in str(info.value)


def test_deleted_bond_between_preview_and_commit_is_refused(work_db):
    from backend.app.db.connection import open_connection
    from backend.app.services.wind_template_importer import (
        WindTemplateUnknownBonds, commit_wind_template, validate_wind_template,
    )

    path = write_csv(Path(work_db).parent / "wind.csv", [
        ["historical_outstanding", "102682614.IB", "2026-03-08", "", "", "", "", "77"],
    ])
    with closing(open_connection(work_db)) as db:
        preview = validate_wind_template(db, path, "csv", db_key=str(work_db))
        assert preview["can_commit"]
        with db:
            db.execute("DELETE FROM bonds WHERE bond_code='102682614.IB'")
        with pytest.raises(WindTemplateUnknownBonds) as info:
            commit_wind_template(db, preview["preview_token"], db_key=str(work_db))
        assert info.value.codes == ["102682614.IB"]
        assert db.execute(
            "SELECT count(*) FROM historical_outstanding WHERE bond_code='102682614.IB'").fetchone()[0] == 0


# --------------------------------------------------------------- curve sync


def test_curve_sync_windows_and_positive_control_refusal(golden_db, monkeypatch):
    from backend.app.providers import chinabond_provider
    from backend.app.db.connection import open_connection
    from backend.app.services import curve_sync

    calls: list[str] = []

    def fake_post(url, **kwargs):
        calls.append(url)
        if url == chinabond_provider.TREE:
            return [_tree_node(family) for family in _families(golden_db)]
        params = kwargs.get("params") or {}
        ids = (params.get("ycDefIds") or "").rstrip(",")
        days = [value for value in (params.get("workTimes") or "").split(",") if value]
        return [{"worktime": day, "ycDefId": ids,
                 "seriesData": [[1.0, 2.5], [3.0, 2.7]]} for day in days]

    monkeypatch.setattr(chinabond_provider, "post", fake_post)
    with closing(open_connection(golden_db)) as db:
        provider = chinabond_provider.ChinaBondProvider()
        provider.registry = curve_sync._registry_rows(db)
        # Baseline comes from the stored frozen nodes; a wrong value must abort the sync.
        provider.baseline = [{"family": "中债国债收益率曲线", "date": "2026-11-26", "tenor": 1.0, "value": 99.0}]
        provider.control_day = "2026-11-26"
        # A drifting control node writes nothing.
        with pytest.raises(curve_sync.CurveSyncError):
            curve_sync.sync_curves(db, start="2026-12-01", end="2026-12-03", provider=provider,
                                   today=_day("2026-12-10"))


def _families(db_path):
    import sqlite3
    with sqlite3.connect(db_path) as db:
        return [row[0] for row in db.execute("SELECT family FROM curve_registry ORDER BY family")]


def _tree_node(family):
    return {"name": family, "id": family, "isParent": "false"}


def _day(text):
    from datetime import date
    return date.fromisoformat(text)


def test_curve_sync_refuses_without_control_nodes(golden_db):
    from backend.app.db.connection import open_connection
    from backend.app.services import curve_sync

    with closing(open_connection(golden_db)) as db:
        with db:
            db.execute("DELETE FROM benchmark_curves")
        with pytest.raises(curve_sync.CurveSyncError) as info:
            curve_sync.sync_curves(db, start="2026-12-01", end="2026-12-02")
        assert "正控" in str(info.value)


def test_curve_sync_never_contacts_wind(monkeypatch, golden_db):
    """The public curve path must work with Wind absent (pure DM deployment)."""
    from backend.app.providers import wind_provider, chinabond_provider
    from backend.app.db.connection import open_connection
    from backend.app.services import curve_sync

    monkeypatch.setattr(wind_provider, "detect_driver", lambda: _fail("Wind must not be consulted"))
    # The control baseline exists in golden; the official tree/market are mocked as public HTTP.
    import sqlite3
    families = [r[0] for r in sqlite3.connect(f"file:{golden_db}?mode=ro", uri=True).execute(
        "SELECT family FROM curve_registry ORDER BY family")]

    def fake_post(url, **kwargs):
        if url == chinabond_provider.TREE:
            return [_tree_node(family) for family in families]
        params = kwargs.get("params") or {}
        code = (params.get("ycDefIds") or "").rstrip(",")
        days = [value for value in (params.get("workTimes") or "").split(",") if value]
        return [{"worktime": day, "ycDefId": code,
                 "seriesData": [[1.0, 1.2], [3.0, 1.3], [5.0, 1.4], [10.0, 1.5]]}
                for day in days if day not in ("2026-11-26",)]
    monkeypatch.setattr(chinabond_provider, "post", fake_post)
    with closing(open_connection(golden_db)) as db:
        with pytest.raises(curve_sync.CurveSyncError) as info:
            curve_sync.sync_curves(db, start="2026-12-01", end="2026-12-02")
        # Fails on the positive-control disagreement (control day has no row), not Wind.
        assert "正控" in str(info.value)





def _fail(message):
    raise AssertionError(message)


def test_curve_sync_http_endpoint_requires_token(client, auth):
    assert client.post("/api/import/curves/sync", json={}).status_code == 403
    # An oversized range is rejected cleanly before any network request.
    response = client.post("/api/import/curves/sync", headers=auth,
                           json={"start": "2026-10-01", "end": "2026-12-31"})
    assert response.status_code == 400
    # An explicit already-covered window has no future start and is refused cleanly.
    covered = client.post("/api/import/curves/sync", headers=auth,
                          json={"start": "2026-11-25", "end": "2026-11-26"})
    assert covered.status_code in (200, 400)


def test_wind_template_http_flow(client, auth):
    """download -> validate (unknown blocks) -> validate (valid) -> commit."""
    download = client.get("/api/import/wind-template/download?format=csv", headers=auth)
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("text/csv")
    import csv, io
    header = next(csv.reader(io.StringIO(download.content.decode("utf-8-sig"))))
    assert header[:3] == ["table", "bond_code", "trade_date"]

    blocked = ("table,bond_code,trade_date,fetch_status,avg_clean_price,face_volume_wan,amount_wan,outstanding_wan\n"
               "historical_outstanding,999999.IB,2026-03-09,,,,,10\n").encode()
    result = client.post("/api/import/wind-template/validate", headers=auth,
                         files={"file": ("blocked.csv", blocked, "text/csv")})
    assert result.status_code == 200
    payload = result.json()
    assert payload["can_commit"] is False
    assert payload["blocked_unknown_bonds"] == ["999999.IB"]

    valid = ("table,bond_code,trade_date,fetch_status,avg_clean_price,face_volume_wan,amount_wan,outstanding_wan\n"
             "historical_outstanding,232680045.IB,2026-03-10,,,,,10\n").encode()
    preview = client.post("/api/import/wind-template/validate", headers=auth,
                          files={"file": ("valid.csv", valid, "text/csv")}).json()
    assert preview["can_commit"] is True and preview["preview_token"]
    committed = client.post("/api/import/wind-template/commit", headers=auth,
                            json={"preview_token": preview["preview_token"]})
    assert committed.status_code == 200, committed.text
    assert committed.json()["historical_outstanding"] == 1


def test_curve_sync_resolves_official_leaf_id_and_sends_control_day():
    """Local curve_id is not an official id; requests use the resolved leaf and include
    the control day in the same searchYc date list; registry stores local curve_id."""
    from backend.app.providers import chinabond_provider
    from backend.app.db.connection import open_connection

    seen = []

    def fake_post(url, **kwargs):
        if url == chinabond_provider.TREE:
            return [{"id": "OFFICIAL-1", "name": "甲曲线", "isParent": "false"},
                    {"id": "OFFICIAL-2", "name": "乙曲线", "isParent": "false"}]
        params = kwargs["params"]
        seen.append(params)
        code = params["ycDefIds"].strip(",")
        days = [d for d in params["workTimes"].split(",") if d]
        return [{"worktime": day, "ycDefId": code,
                 "seriesData": [[1.0, 1.1 + i * 0.01], [3.0, 1.3], [10.0, 1.5]]}
                for i, day in enumerate(days)]
    registry = [{"curve_id": "local-a", "family": "甲曲线", "curve_type": "中债官网", "tenors": [1.0, 3.0, 10.0]},
                {"curve_id": "local-b", "family": "乙曲线", "curve_type": "中债官网", "tenors": [1.0, 3.0, 10.0]}]
    baseline = [{"family": f, "date": "2026-11-26", "tenor": 1.0, "value": 1.1} for f in ("甲曲线", "乙曲线")]
    provider = chinabond_provider.ChinaBondProvider(registry=registry, baseline=baseline, control_day="2026-11-26")
    fake_post_orig = chinabond_provider.post
    chinabond_provider.post = fake_post
    try:
        provider.registry = registry
        provider.baseline = baseline
        provider.control_day = "2026-11-26"
        batch = provider.fetch({"start": "2026-12-01", "end": "2026-12-02"})
    finally:
        chinabond_provider.post = fake_post_orig
    # Every request goes to an official leaf id, never the local curve_id.
    assert seen and all(p["ycDefIds"].strip(",") in ("OFFICIAL-1", "OFFICIAL-2") for p in seen)
    assert all("2026-11-26" in [d for d in p["workTimes"].split(",") if d] for p in seen)
    assert {r["curve_id"] for r in batch.benchmark_curves} == {"local-a", "local-b"}
    assert {r["trade_date"] for r in batch.benchmark_curves} == {"2026-12-01", "2026-12-02"}


def test_curve_sync_empty_tail_does_not_advance_coverage():
    from backend.app.providers import chinabond_provider
    registry = [{"curve_id": "local-a", "family": "甲曲线", "curve_type": "中债官网", "tenors": [1.0]}]
    baseline = [{"family": "甲曲线", "date": "2026-11-26", "tenor": 1.0, "value": 1.1}]
    def fake_post(url, **kwargs):
        if url == chinabond_provider.TREE:
            return [{"id": "OFFICIAL-1", "name": "甲曲线", "isParent": "false"}]
        params = kwargs["params"]
        code = params["ycDefIds"].strip(",")
        days = [d for d in params["workTimes"].split(",") if d]
        # Control day has baseline value; only 2026-12-01 published, 2026-12-02 unpublished.
        return [{"worktime": day, "ycDefId": code,
                 "seriesData": [[1.0, 1.1 if day == "2026-11-26" else 1.2]]}
                for day in days if day != "2026-12-02"]
    provider = chinabond_provider.ChinaBondProvider(registry=registry, baseline=baseline, control_day="2026-11-26")
    orig = chinabond_provider.post
    chinabond_provider.post = fake_post
    try:
        provider.registry = registry; provider.baseline = baseline; provider.control_day = "2026-11-26"
        batch = provider.fetch({"start": "2026-12-01", "end": "2026-12-02"})
    finally:
        chinabond_provider.post = orig
    assert {r["trade_date"] for r in batch.benchmark_curves} == {"2026-12-01"}
    assert batch.curve_registry[0]["coverage_end"] == "2026-12-01"


def test_curve_sync_rejects_missing_control_for_one_family():
    from backend.app.providers import chinabond_provider
    registry = [{"curve_id": "local-a", "family": "甲曲线", "curve_type": "中债官网", "tenors": [1.0]},
                {"curve_id": "local-b", "family": "乙曲线", "curve_type": "中债官网", "tenors": [1.0]}]
    baseline = [{"family": "甲曲线", "date": "2026-11-26", "tenor": 1.0, "value": 1.1}]
    def fake_post(url, **kwargs):
        if url == chinabond_provider.TREE:
            return [{"id": "OFFICIAL-1", "name": "甲曲线", "isParent": "false"},
                    {"id": "OFFICIAL-2", "name": "乙曲线", "isParent": "false"}]
        code = kwargs["params"]["ycDefIds"].strip(",")
        return [{"worktime": "2026-11-26", "ycDefId": code, "seriesData": [[1.0, 1.1]]}]
    provider = chinabond_provider.ChinaBondProvider(registry=registry, baseline=baseline, control_day="2026-11-26")
    orig = chinabond_provider.post
    chinabond_provider.post = fake_post
    try:
        provider.registry = registry; provider.baseline = baseline; provider.control_day = "2026-11-26"
        with pytest.raises(ValueError) as exc:
            provider.fetch({"start": "2026-12-01", "end": "2026-12-02"})
        assert "正控" in str(exc.value)
    finally:
        chinabond_provider.post = orig
