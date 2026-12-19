from __future__ import annotations

import sqlite3
from pathlib import Path

import openpyxl
import pytest

from backend.app.db.connection import init_database
from backend.app.services import workspace_store
from backend.app.services.agent_tools import (
    BLOCKED_TABLES,
    MAX_SQL_ROWS,
    AgentToolError,
    export_query_to_xlsx,
    get_schema_dictionary,
    get_skill,
    list_saved_workspaces,
    list_skills,
    list_tables,
    run_readonly_sql,
)


EXPECTED_BUSINESS_TABLES = {
    "bonds",
    "dm_valuations",
    "dm_trades",
    "wind_interbank_daily",
    "dm_exchange_daily",
    "historical_outstanding",
    "market_calendar",
    "curve_registry",
    "benchmark_curves",
}


def _seed_db(db_path: Path) -> Path:
    init_database(db_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO bonds (bond_code, short_name, issuer, market, issue_size_wan, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("123456.IB", "示例债A", "示例发行人", "IB", 100000.0, "2026-12-01T00:00:00Z"),
        )
        conn.execute(
            "INSERT INTO bonds (bond_code, short_name, issuer, market, issue_size_wan, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("654321.SH", "示例债B", "另一发行人", "SH", 50000.0, "2026-12-01T00:00:00Z"),
        )
        conn.execute(
            "INSERT INTO dm_valuations "
            "(bond_code, trade_date, clean_price, ytm_pct, yte_pct, tenor_years, valuation_source, imported_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("123456.IB", "2026-12-10", 101.25, 2.35, 2.15, 2.5, "DM中债估值", "2026-12-10T00:00:00Z"),
        )
        conn.execute(
            "INSERT INTO wind_interbank_daily "
            "(bond_code, trade_date, fetch_status, avg_clean_price, face_volume_wan, amount_wan, source_label, imported_at) "
            "VALUES (?, ?, 'OK', 101.20, 5000.0, 5060.0, 'Wind Excel', '2026-12-10T00:00:00Z')",
            ("123456.IB", "2026-12-10"),
        )
        conn.execute(
            "INSERT INTO wind_interbank_daily "
            "(bond_code, trade_date, fetch_status, avg_clean_price, face_volume_wan, amount_wan, source_label, imported_at) "
            "VALUES (?, ?, 'NO_TRADE', NULL, NULL, NULL, 'Wind Excel', '2026-12-11T00:00:00Z')",
            ("123456.IB", "2026-12-11"),
        )
        conn.execute(
            "INSERT INTO import_plans "
            "(plan_id, status, channel_mode, backfill_wind_gaps, date_start, date_end, created_at, updated_at) "
            "VALUES ('plan-1', 'COMPLETED', 'DM_ONLY', 0, '2026-01-01', '2026-12-01', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO import_plan_items "
            "(plan_id, bond_code, action_type, status, updated_at) "
            "VALUES ('plan-1', '123456.IB', 'FULL', 'DONE', '2026-12-01T00:00:00Z')"
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def _seed_workspaces(data_dir: Path) -> None:
    workspace_store.create_workspace(
        data_dir,
        {
            "name": "城投观察篮子",
            "note": "重点跟踪高评级流动性",
            "sections": ["config", "market"],
            "landingRoute": "market",
            "summary": {
                "bondCount": 1,
                "curveCount": 0,
                "bondCodesPreview": ["123456.IB"],
            },
            "snapshot": {
                "config": {
                    "ids": ["123456.IB"],
                    "hidden": [],
                    "start": "2026-01-01",
                    "end": "2026-12-15",
                }
            },
        },
    )
    workspace_store.create_workspace(
        data_dir,
        {
            "name": "Exchange Tech Portfolio",
            "note": "alpha spread check",
            "sections": ["config", "chips"],
            "landingRoute": "chips",
            "summary": {
                "bondCount": 1,
                "curveCount": 0,
                "bondCodesPreview": ["654321.SH"],
            },
            "snapshot": {
                "config": {
                    "ids": ["654321.SH", "CURVE_AAA_3Y"],
                    "hidden": [],
                    "start": "2026-06-01",
                    "end": "2026-12-15",
                }
            },
        },
    )


def test_list_tables_returns_nine_business_tables_and_excludes_runtime(tmp_path: Path) -> None:
    db = _seed_db(tmp_path / "obs.sqlite")
    tables = list_tables(db)
    names = {item["table"] for item in tables}
    assert names == EXPECTED_BUSINESS_TABLES
    assert names.isdisjoint(BLOCKED_TABLES)
    assert len(tables) == 9

    by_name = {item["table"]: item for item in tables}
    assert by_name["bonds"]["chinese_name"] == "债券基本要素"
    assert by_name["bonds"]["default_source"] == "DM / Wind"
    assert by_name["bonds"]["row_count"] == 2
    assert by_name["wind_interbank_daily"]["row_count"] == 2
    assert by_name["dm_valuations"]["row_count"] == 1
    assert by_name["dm_trades"]["row_count"] == 0


def test_get_schema_dictionary_full_and_filtered(tmp_path: Path) -> None:
    full = get_schema_dictionary()
    assert isinstance(full, dict)
    assert set(full["tables"].keys()) == EXPECTED_BUSINESS_TABLES
    assert len(full["caliber_warnings"]) >= 3
    warnings_text = " ".join(full["caliber_warnings"])
    assert "outstanding_wan" in warnings_text
    assert "NO_TRADE" in warnings_text
    assert "YTM" in warnings_text and "YTE" in warnings_text

    subset = get_schema_dictionary(["bonds", "wind_interbank_daily"])
    assert set(subset["tables"].keys()) == {"bonds", "wind_interbank_daily"}
    assert "outstanding_wan" not in subset["tables"]["bonds"]["columns"]
    assert "fetch_status" in subset["tables"]["wind_interbank_daily"]["columns"]

    with pytest.raises(AgentToolError):
        get_schema_dictionary(["import_plans"])
    with pytest.raises(AgentToolError):
        get_schema_dictionary(["nonexistent_table"])


def test_list_saved_workspaces_reads_and_filters(tmp_path: Path) -> None:
    assert list_saved_workspaces(tmp_path) == []
    _seed_workspaces(tmp_path)

    all_items = list_saved_workspaces(tmp_path)
    assert len(all_items) == 2

    # Filter by Chinese name
    assert [w["name"] for w in list_saved_workspaces(tmp_path, "城投")] == ["城投观察篮子"]
    # Filter by note (case-insensitive)
    assert [w["name"] for w in list_saved_workspaces(tmp_path, "ALPHA")] == ["Exchange Tech Portfolio"]
    # Filter by bondCodesPreview
    assert [w["name"] for w in list_saved_workspaces(tmp_path, "123456.ib")] == ["城投观察篮子"]
    # Filter by snapshot.config.ids
    assert [w["name"] for w in list_saved_workspaces(tmp_path, "curve_aaa")] == ["Exchange Tech Portfolio"]
    # No match
    assert list_saved_workspaces(tmp_path, "no-such-keyword") == []


def test_run_readonly_sql_allows_select_and_with_cte(tmp_path: Path) -> None:
    db = _seed_db(tmp_path / "obs.sqlite")

    res = run_readonly_sql(
        db,
        "-- leading comment\nSELECT bond_code, short_name, market FROM bonds ORDER BY bond_code;",
    )
    assert res["columns"] == ["bond_code", "short_name", "market"]
    assert res["row_count"] == 2
    assert res["truncated"] is False
    assert isinstance(res["elapsed_ms"], (int, float))
    assert res["rows"][0] == ["123456.IB", "示例债A", "IB"]

    cte_res = run_readonly_sql(
        db,
        """
        /* block comment */
        WITH active AS (
            SELECT bond_code, face_volume_wan
            FROM wind_interbank_daily
            WHERE fetch_status = 'OK'
        )
        SELECT b.short_name, a.face_volume_wan
        FROM active a
        JOIN bonds b ON b.bond_code = a.bond_code
        """,
    )
    assert cte_res["row_count"] == 1
    assert cte_res["rows"] == [["示例债A", 5000.0]]


@pytest.mark.parametrize(
    "bad_sql",
    [
        "",
        "   -- just a comment\n  ",
        "INSERT INTO bonds (bond_code, short_name, issuer, market, updated_at) VALUES ('x', 'x', 'x', 'IB', '2026')",
        "UPDATE bonds SET short_name = 'hacked'",
        "DELETE FROM bonds",
        "DROP TABLE bonds",
        "ALTER TABLE bonds ADD COLUMN extra TEXT",
        "ATTACH DATABASE ':memory:' AS other",
        "PRAGMA writable_schema=1",
        "SELECT 1; DROP TABLE bonds",
        "SELECT 1; SELECT 2",
        "SELECT * FROM import_plans",
        "SELECT * FROM import_plan_items",
        "SELECT * FROM sqlite_master",
        "SELECT * FROM sqlite_schema",
        "WITH t AS (SELECT * FROM import_plans) SELECT * FROM t",
        "WITH t AS (SELECT 1) DELETE FROM bonds",
    ],
)
def test_run_readonly_sql_rejects_unsafe_or_blocked_queries(tmp_path: Path, bad_sql: str) -> None:
    db = _seed_db(tmp_path / "obs.sqlite")
    with pytest.raises(AgentToolError):
        run_readonly_sql(db, bad_sql)


def test_run_readonly_sql_truncates_and_clamps_max_rows(tmp_path: Path) -> None:
    db = _seed_db(tmp_path / "obs.sqlite")
    conn = sqlite3.connect(db)
    try:
        conn.executemany(
            "INSERT INTO bonds (bond_code, short_name, issuer, market, updated_at) VALUES (?, ?, ?, 'IB', '2026-12-01T00:00:00Z')",
            [(f"T{i:04d}.IB", f"测试债{i}", "测试主体") for i in range(1200)],
        )
        conn.commit()
    finally:
        conn.close()

    small = run_readonly_sql(db, "SELECT bond_code FROM bonds ORDER BY bond_code", max_rows=5)
    assert small["row_count"] == 5
    assert small["truncated"] is True

    over = run_readonly_sql(db, "SELECT bond_code FROM bonds ORDER BY bond_code", max_rows=5000)
    assert over["row_count"] == MAX_SQL_ROWS
    assert over["truncated"] is True

    low = run_readonly_sql(db, "SELECT bond_code FROM bonds ORDER BY bond_code", max_rows=0)
    assert low["row_count"] == 1
    assert low["truncated"] is True


def test_run_readonly_sql_recursive_cte_timeout(tmp_path: Path) -> None:
    db = _seed_db(tmp_path / "obs.sqlite")
    with pytest.raises(AgentToolError, match="超时"):
        run_readonly_sql(
            db,
            "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 100000000) SELECT COUNT(*) FROM cnt",
            timeout_ms=100,
        )


def test_export_query_to_xlsx_chinese_headers_and_extension_guard(tmp_path: Path) -> None:
    db = _seed_db(tmp_path / "obs.sqlite")
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    # Default output under <data_dir>/exports/ with 2-row zh_en headers
    result = export_query_to_xlsx(
        db,
        data_dir,
        "SELECT bond_code, short_name, issue_size_wan FROM bonds ORDER BY bond_code",
        sheet_name="债券清单",
        chinese_headers=True,
    )
    out_file = Path(result["file_path"])
    assert out_file.exists()
    assert out_file.suffix.lower() == ".xlsx"
    assert out_file.parent == (data_dir / "exports").resolve()
    assert result["row_count"] == 2

    wb = openpyxl.load_workbook(out_file, read_only=True)
    try:
        assert "债券清单" in wb.sheetnames
        rows = list(wb["债券清单"].iter_rows(values_only=True))
    finally:
        wb.close()

    assert rows[0] == ("券码", "简称", "发行规模（万元）")
    assert rows[1] == ("bond_code", "short_name", "issue_size_wan")
    assert rows[2] == ("123456.IB", "示例债A", 100000.0)
    assert rows[3] == ("654321.SH", "示例债B", 50000.0)

    # Reject non-.xlsx extension
    with pytest.raises(AgentToolError):
        export_query_to_xlsx(
            db,
            data_dir,
            "SELECT bond_code FROM bonds",
            out_path=str(data_dir / "exports" / "bad.csv"),
        )


def test_export_query_to_xlsx_rejects_path_traversal(tmp_path: Path) -> None:
    db = _seed_db(tmp_path / "obs.sqlite")
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    with pytest.raises(AgentToolError, match="exports"):
        export_query_to_xlsx(
            db,
            data_dir,
            "SELECT bond_code FROM bonds",
            out_path="../outside.xlsx",
        )

    with pytest.raises(AgentToolError, match="exports"):
        export_query_to_xlsx(
            db,
            data_dir,
            "SELECT bond_code FROM bonds",
            out_path=str((tmp_path / "outside_abs.xlsx").resolve()),
        )


def test_export_query_to_xlsx_formula_escaping_and_sheet_sanitization(tmp_path: Path) -> None:
    db = _seed_db(tmp_path / "obs.sqlite")
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    result = export_query_to_xlsx(
        db,
        data_dir,
        "SELECT '=1+1' AS f1, '+cmd' AS f2, '-1' AS f3, '@SUM(A1)' AS f4, 'ok' AS f5",
        out_path="safe/formula_test.xlsx",
        sheet_name="YTM/YTE:对比*[1]?",
        chinese_headers=False,
    )
    out_file = Path(result["file_path"])
    assert out_file.exists()
    assert out_file.is_relative_to((data_dir / "exports").resolve())

    wb = openpyxl.load_workbook(out_file, read_only=True)
    try:
        assert len(wb.sheetnames) == 1
        title = wb.sheetnames[0]
        assert len(title) <= 31
        rows = list(wb[title].iter_rows(values_only=True))
    finally:
        wb.close()

    assert rows[0] == ("f1", "f2", "f3", "f4", "f5")
    assert rows[1] == ("'=1+1", "'+cmd", "'-1", "'@SUM(A1)", "ok")


def test_export_query_to_xlsx_converts_non_finite_floats_to_none(tmp_path: Path) -> None:
    db = _seed_db(tmp_path / "obs.sqlite")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    result = export_query_to_xlsx(
        db,
        data_dir,
        "SELECT 'ok' AS label, 1e999 AS pos_inf, -1e999 AS neg_inf",
        out_path="nonfinite.xlsx",
        chinese_headers=False,
    )
    wb = openpyxl.load_workbook(result["file_path"])
    try:
        rows = list(wb.active.iter_rows(values_only=True))
    finally:
        wb.close()
    assert rows[0] == ("label", "pos_inf", "neg_inf")
    assert rows[1] == ("ok", None, None)


def test_export_query_to_xlsx_max_rows_param(tmp_path: Path) -> None:
    db = _seed_db(tmp_path / "obs.sqlite")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    sql = "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 50) SELECT x AS n FROM cnt"

    # max_rows truncates the export and flags it
    limited = export_query_to_xlsx(
        db,
        data_dir,
        sql,
        out_path="limited.xlsx",
        chinese_headers=False,
        max_rows=10,
    )
    assert limited["row_count"] == 10
    assert limited["truncated"] is True
    wb = openpyxl.load_workbook(limited["file_path"])
    try:
        rows = list(wb.active.iter_rows(values_only=True))
    finally:
        wb.close()
    assert rows[0] == ("n",)
    assert len(rows) == 11

    # default exports the full result set without truncation
    full = export_query_to_xlsx(
        db,
        data_dir,
        sql,
        out_path="full.xlsx",
        chinese_headers=False,
    )
    assert full["row_count"] == 50
    assert full["truncated"] is False

    # values above the hard cap are clamped instead of rejected
    capped = export_query_to_xlsx(
        db,
        data_dir,
        sql,
        out_path="capped.xlsx",
        chinese_headers=False,
        max_rows=999_999_999,
    )
    assert capped["row_count"] == 50
    assert capped["truncated"] is False


def test_list_skills_and_get_skill() -> None:
    skills = list_skills()
    ids = [s["skill_id"] for s in skills]
    assert ids == [
        "bond_liquidity_review",
        "credit_spread_comparison",
        "workspace_quick_brief",
    ]
    for skill in skills:
        assert skill["title"]
        assert skill["when_to_use"]
        assert isinstance(skill["tags"], list) and len(skill["tags"]) > 0

    detail = get_skill("bond_liquidity_review")
    assert detail["skill_id"] == "bond_liquidity_review"
    assert "outstanding_wan" in detail["content"]
    assert "NO_TRADE" in detail["content"]
    assert "SELECT" in detail["content"]

    with pytest.raises(AgentToolError):
        get_skill("unknown_skill_id")
