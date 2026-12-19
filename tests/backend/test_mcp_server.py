from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import openpyxl
import pytest

from backend.app.db.connection import init_database
from backend.app.services import workspace_store


EXPECTED_TOOLS = {
    "list_tables",
    "get_schema_dictionary",
    "list_saved_workspaces",
    "run_readonly_sql",
    "export_query_to_xlsx",
    "list_skills",
    "get_skill",
}


def _seed_data_dir(data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "observatory_v2.sqlite"
    init_database(db_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO bonds (bond_code, short_name, issuer, market, issue_size_wan, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("123456.IB", "测试债A", "测试发行人", "IB", 100000.0, "2026-12-01T00:00:00Z"),
        )
        conn.execute(
            "INSERT INTO dm_valuations "
            "(bond_code, trade_date, clean_price, ytm_pct, yte_pct, tenor_years, valuation_source, imported_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("123456.IB", "2026-12-10", 101.25, 2.35, 2.15, 2.5, "DM中债估值", "2026-12-10T00:00:00Z"),
        )
        conn.commit()
    finally:
        conn.close()

    workspace_store.create_workspace(
        data_dir,
        {
            "name": "测试自选方案",
            "note": "MCP 联调",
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
    return data_dir


def _run_session(messages: list[dict | str], data_dir: Path) -> list[dict]:
    from backend.app.mcp_server import serve_stdio

    lines = [
        msg if isinstance(msg, str) else json.dumps(msg, ensure_ascii=False)
        for msg in messages
    ]
    in_stream = io.StringIO("\n".join(lines) + "\n")
    out_stream = io.StringIO()
    serve_stdio(in_stream=in_stream, out_stream=out_stream, data_dir_override=data_dir)
    raw_lines = [line for line in out_stream.getvalue().splitlines() if line.strip()]
    return [json.loads(line) for line in raw_lines]


def test_initialize_notifications_ping_and_errors(tmp_path: Path) -> None:
    data_dir = _seed_data_dir(tmp_path / "data")
    responses = _run_session(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            "{not valid json",
            {"jsonrpc": "2.0", "id": 3, "method": "does/not/exist"},
        ],
        data_dir,
    )

    assert len(responses) == 4
    init_resp, ping_resp, parse_err, unknown_err = responses

    assert init_resp["id"] == 1
    result = init_resp["result"]
    assert result["protocolVersion"] == "2024-11-05"
    assert result["capabilities"] == {"tools": {}, "resources": {}, "prompts": {}}
    assert result["serverInfo"] == {"name": "bond-observatory-mcp", "version": "1.0.0"}
    instructions = result["instructions"]
    assert "outstanding_wan" in instructions
    assert "YTM" in instructions and "YTE" in instructions
    assert "NO_TRADE" in instructions
    assert "skill_id" in instructions

    assert ping_resp == {"jsonrpc": "2.0", "id": 2, "result": {}}
    assert parse_err["error"]["code"] == -32700
    assert unknown_err["id"] == 3
    assert unknown_err["error"]["code"] == -32601


def test_tools_list_and_calls(tmp_path: Path) -> None:
    data_dir = _seed_data_dir(tmp_path / "data")
    export_file = data_dir / "exports" / "mcp_out.xlsx"

    responses = _run_session(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_tables", "arguments": {}}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "get_schema_dictionary", "arguments": {"tables": ["bonds"]}},
            },
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "list_saved_workspaces", "arguments": {"query": "测试"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "run_readonly_sql",
                    "arguments": {"sql": "SELECT bond_code, short_name FROM bonds", "max_rows": 10},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "run_readonly_sql",
                    "arguments": {"sql": "DELETE FROM bonds"},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {
                    "name": "export_query_to_xlsx",
                    "arguments": {
                        "sql": "SELECT bond_code, short_name FROM bonds",
                        "out_path": str(export_file),
                        "sheet_name": "MCP",
                        "chinese_headers": True,
                    },
                },
            },
            {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "list_skills", "arguments": {}}},
        ],
        data_dir,
    )

    by_id = {resp["id"]: resp for resp in responses}

    tools = by_id[1]["result"]["tools"]
    assert {tool["name"] for tool in tools} == EXPECTED_TOOLS
    for tool in tools:
        assert "description" in tool and tool["description"]
        assert tool["inputSchema"]["type"] == "object"

    # list_tables
    tables_res = by_id[2]["result"]
    assert tables_res["isError"] is False
    tables = json.loads(tables_res["content"][0]["text"])
    assert len(tables) == 9
    bonds_entry = next(item for item in tables if item["table"] == "bonds")
    assert bonds_entry["row_count"] == 1

    # get_schema_dictionary
    schema_res = by_id[3]["result"]
    assert schema_res["isError"] is False
    schema_payload = json.loads(schema_res["content"][0]["text"])
    assert list(schema_payload["tables"].keys()) == ["bonds"]

    # list_saved_workspaces
    ws_res = by_id[4]["result"]
    assert ws_res["isError"] is False
    ws_items = json.loads(ws_res["content"][0]["text"])
    assert len(ws_items) == 1
    assert ws_items[0]["name"] == "测试自选方案"

    # run_readonly_sql SELECT
    sql_ok = by_id[5]["result"]
    assert sql_ok["isError"] is False
    sql_payload = json.loads(sql_ok["content"][0]["text"])
    assert sql_payload["columns"] == ["bond_code", "short_name"]
    assert sql_payload["rows"] == [["123456.IB", "测试债A"]]

    # run_readonly_sql DELETE -> isError: True
    sql_bad = by_id[6]["result"]
    assert sql_bad["isError"] is True
    assert sql_bad["content"][0]["text"]

    # export_query_to_xlsx
    export_res = by_id[7]["result"]
    assert export_res["isError"] is False
    export_payload = json.loads(export_res["content"][0]["text"])
    assert export_payload["row_count"] == 1
    assert export_file.exists()
    wb = openpyxl.load_workbook(export_file)
    try:
        assert wb.active.title == "MCP"
        assert wb.active.max_row == 3
    finally:
        wb.close()

    # list_skills -> follow up get_skill
    skills_res = by_id[8]["result"]
    assert skills_res["isError"] is False
    skills = json.loads(skills_res["content"][0]["text"])
    assert len(skills) >= 1
    skill_id = skills[0]["skill_id"]

    skill_responses = _run_session(
        [
            {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "get_skill", "arguments": {"skill_id": skill_id}}},
            {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "get_skill", "arguments": {"skill_id": "nonexistent-skill"}}},
            {"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "unknown_tool", "arguments": {}}},
        ],
        data_dir,
    )
    s_by_id = {resp["id"]: resp for resp in skill_responses}
    assert s_by_id[10]["result"]["isError"] is False
    skill_payload = json.loads(s_by_id[10]["result"]["content"][0]["text"])
    assert skill_payload["skill_id"] == skill_id
    assert skill_payload["content"]
    assert s_by_id[11]["result"]["isError"] is True
    assert s_by_id[12]["result"]["isError"] is True


def test_export_query_to_xlsx_max_rows_argument(tmp_path: Path) -> None:
    data_dir = _seed_data_dir(tmp_path / "data")
    recursive_sql = (
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 50) "
        "SELECT x AS n FROM cnt"
    )
    responses = _run_session(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "export_query_to_xlsx",
                    "arguments": {
                        "sql": recursive_sql,
                        "out_path": "max_rows.xlsx",
                        "chinese_headers": False,
                        "max_rows": 10,
                    },
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "export_query_to_xlsx",
                    "arguments": {"sql": recursive_sql, "max_rows": "abc"},
                },
            },
        ],
        data_dir,
    )
    by_id = {resp["id"]: resp for resp in responses}

    # schema exposes the new optional parameter
    tools = by_id[1]["result"]["tools"]
    export_tool = next(tool for tool in tools if tool["name"] == "export_query_to_xlsx")
    max_rows_prop = export_tool["inputSchema"]["properties"]["max_rows"]
    assert max_rows_prop["type"] == "integer"
    assert max_rows_prop["minimum"] == 1
    assert max_rows_prop["maximum"] == 100000

    # call honours max_rows and reports truncation
    ok = by_id[2]["result"]
    assert ok["isError"] is False
    payload = json.loads(ok["content"][0]["text"])
    assert payload["row_count"] == 10
    assert payload["truncated"] is True
    export_file = data_dir / "exports" / "max_rows.xlsx"
    assert export_file.exists()

    # non-integer max_rows is rejected with a readable error
    bad = by_id[3]["result"]
    assert bad["isError"] is True
    assert "max_rows" in bad["content"][0]["text"]


def test_mcp_explicit_null_arguments_fall_back_to_defaults(tmp_path: Path) -> None:
    data_dir = _seed_data_dir(tmp_path / "data")
    responses = _run_session(
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "run_readonly_sql",
                    "arguments": {"sql": "SELECT bond_code FROM bonds", "max_rows": None},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "export_query_to_xlsx",
                    "arguments": {
                        "sql": "SELECT bond_code, short_name FROM bonds",
                        "sheet_name": None,
                        "chinese_headers": None,
                    },
                },
            },
        ],
        data_dir,
    )
    by_id = {resp["id"]: resp for resp in responses}

    sql_res = by_id[1]["result"]
    assert sql_res["isError"] is False
    sql_payload = json.loads(sql_res["content"][0]["text"])
    assert sql_payload["row_count"] == 1

    export_res = by_id[2]["result"]
    assert export_res["isError"] is False
    export_payload = json.loads(export_res["content"][0]["text"])
    out_file = Path(export_payload["file_path"])
    assert out_file.exists()
    wb = openpyxl.load_workbook(out_file, read_only=True)
    try:
        assert wb.active.title == "查询结果"
        rows = list(wb.active.iter_rows(values_only=True))
    finally:
        wb.close()
    assert rows[0] == ("券码", "简称")
    assert rows[1] == ("bond_code", "short_name")
    assert rows[2] == ("123456.IB", "测试债A")


def test_resources_and_prompts(tmp_path: Path) -> None:
    data_dir = _seed_data_dir(tmp_path / "data")
    list_resps = _run_session(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "resources/list"},
            {"jsonrpc": "2.0", "id": 2, "method": "prompts/list"},
        ],
        data_dir,
    )
    resources = list_resps[0]["result"]["resources"]
    prompts = list_resps[1]["result"]["prompts"]
    assert len(resources) >= 1
    assert len(prompts) == len(resources)

    first_res = resources[0]
    first_prompt = prompts[0]
    assert first_res["uri"].startswith("bond-observatory://skills/")
    assert first_res["mimeType"] == "text/markdown"
    assert first_prompt["arguments"] == [
        {"name": "query", "description": "分析对象或补充要求", "required": False}
    ]

    detail_resps = _run_session(
        [
            {"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": first_res["uri"]}},
            {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "bond-observatory://invalid/foo"}},
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "prompts/get",
                "params": {"name": first_prompt["name"], "arguments": {"query": "分析 123456.IB"}},
            },
        ],
        data_dir,
    )
    d_by_id = {resp["id"]: resp for resp in detail_resps}

    read_ok = d_by_id[3]["result"]["contents"]
    assert len(read_ok) == 1
    assert read_ok[0]["uri"] == first_res["uri"]
    assert read_ok[0]["mimeType"] == "text/markdown"
    assert read_ok[0]["text"]

    assert d_by_id[4]["error"]["code"] in (-32602, -32002)

    prompt_ok = d_by_id[5]["result"]
    assert prompt_ok["description"]
    assert prompt_ok["messages"][0]["role"] == "user"
    prompt_text = prompt_ok["messages"][0]["content"]["text"]
    assert read_ok[0]["text"] in prompt_text
    assert "分析 123456.IB" in prompt_text


def test_subprocess_stdio_e2e_no_stdout_pollution(tmp_path: Path) -> None:
    data_dir = _seed_data_dir(tmp_path / "e2e_data")
    env = dict(os.environ)
    env["BOND_OBS_DATA_DIR"] = str(data_dir)
    env["PYTHONUTF8"] = "1"

    proc = subprocess.Popen(
        [sys.executable, "-m", "backend.app.mcp_server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    try:
        payload = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
                json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_tables", "arguments": {}}}),
            ]
        ) + "\n"
        stdout, stderr = proc.communicate(payload, timeout=15)
    finally:
        if proc.poll() is None:
            proc.kill()

    assert proc.returncode == 0, f"stderr={stderr}"
    lines = [line for line in stdout.splitlines() if line.strip()]
    assert len(lines) == 3, f"expected pure JSON-RPC lines, got stdout={stdout!r}"
    parsed = [json.loads(line) for line in lines]
    assert parsed[0]["id"] == 1
    assert parsed[0]["result"]["protocolVersion"] == "2024-11-05"
    assert {tool["name"] for tool in parsed[1]["result"]["tools"]} == EXPECTED_TOOLS
    assert parsed[2]["result"]["isError"] is False
