from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TextIO

from backend.app.paths import DATABASE_FILENAME, get_data_dir
from backend.app.services import agent_tools
from backend.app.services.agent_tools import AgentToolError
from backend.app.services.workspace_store import WorkspaceStoreError


PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "bond-observatory-mcp"
SERVER_VERSION = "1.0.0"
SKILL_URI_PREFIX = "bond-observatory://skills/"

ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_INTERNAL = -32603
ERR_RESOURCE_NOT_FOUND = -32002


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "list_tables",
        "description": "列出本地只读数据库中的 9 张业务表及其当前行数、中文名与默认来源。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_schema_dictionary",
        "description": "获取业务表字段字典、主键、单位及口径警示；可按 tables 过滤指定表。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tables": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：只返回指定的英文表名列表",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_saved_workspaces",
        "description": "列出用户已保存的自选方案/观察篮子，可按关键字筛选名称、备注或券码。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "可选：不区分大小写的关键字筛选",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "run_readonly_sql",
        "description": "执行单条严格只读的 SELECT 或 WITH SQL 查询（自动限制行数与超时，禁止访问内部表）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "description": "单条以 SELECT 或 WITH 开头的 SQLite 只读查询",
                },
                "max_rows": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 1000,
                    "description": "可选：最大返回行数（默认 200，上限 1000）",
                },
            },
            "required": ["sql"],
            "additionalProperties": False,
        },
    },
    {
        "name": "export_query_to_xlsx",
        "description": "执行只读 SQL 查询并将结果导出为 Excel (.xlsx) 文件。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "description": "单条以 SELECT 或 WITH 开头的 SQLite 只读查询",
                },
                "out_path": {
                    "type": "string",
                    "description": "可选：目标 .xlsx 路径；省略则导出到数据目录 exports/ 下",
                },
                "sheet_name": {
                    "type": "string",
                    "description": "可选：工作表名称（默认“查询结果”）",
                },
                "chinese_headers": {
                    "type": "boolean",
                    "description": "可选：是否将列名映射为中文表头（默认 true）",
                },
                "max_rows": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100000,
                    "description": "可选：最大导出行数（默认 100000，上限 100000）；超出上限会被截断并在 truncated 字段标记",
                },
            },
            "required": ["sql"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_skills",
        "description": "列出内置投研 Skill 的元数据索引（skill_id、标题、适用场景与标签）。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_skill",
        "description": "按 skill_id 读取内置投研 Skill 的完整 Markdown 操作手册。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "skill_id": {
                    "type": "string",
                    "description": "内置 Skill 的唯一标识",
                }
            },
            "required": ["skill_id"],
            "additionalProperties": False,
        },
    },
]


def _build_instructions() -> str:
    skills = agent_tools.list_skills()
    lines: list[str] = [
        "Bond Observatory 只读投研 MCP 服务。",
        "",
        "## 核心口径约束",
        "- 金额与存量统一单位为万元：`outstanding_wan`、`issue_size_wan`、`face_volume_wan`、`amount_wan` 均为万元；展示亿元须除以 10000。",
        "- 严格区分 `YTM`（到期收益率 `ytm_pct`）与 `YTE`（行权收益率 `yte_pct`），严禁混算；使用 `display_yield_pct` 时必须按 `yield_basis` 分组。",
        "- `wind_interbank_daily.fetch_status='NO_TRADE'` 代表确认无成交，成交价量为空（NULL），不可当 0 参与统计或均值计算。",
        "",
        "## 内置投研 Skill 触发索引",
        "| skill_id | title | when_to_use |",
        "| --- | --- | --- |",
    ]
    for skill in skills:
        sid = str(skill.get("skill_id", "")).replace("|", "\\|")
        title = str(skill.get("title", "")).replace("|", "\\|")
        when = str(skill.get("when_to_use", "")).replace("|", "\\|")
        lines.append(f"| {sid} | {title} | {when} |")
    lines.append("")
    lines.append("执行具体分析前，请优先调用 `get_skill` 或读取对应 `bond-observatory://skills/<skill_id>` 资源。")
    return "\n".join(lines)


def _jsonrpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _resolve_paths(data_dir_override: Path | str | None) -> tuple[Path, Path]:
    data_dir = Path(data_dir_override).expanduser() if data_dir_override is not None else get_data_dir()
    return data_dir, data_dir / DATABASE_FILENAME


def _call_tool(name: str, arguments: dict[str, Any], data_dir_override: Path | str | None) -> dict[str, Any]:
    try:
        data_dir, db_path = _resolve_paths(data_dir_override)
        if name == "list_tables":
            payload: Any = agent_tools.list_tables(db_path)
        elif name == "get_schema_dictionary":
            tables = arguments.get("tables")
            payload = agent_tools.get_schema_dictionary(tables=tables)
        elif name == "list_saved_workspaces":
            query = arguments.get("query", "")
            payload = agent_tools.list_saved_workspaces(data_dir, query=str(query or ""))
        elif name == "run_readonly_sql":
            if "sql" not in arguments:
                raise AgentToolError("缺少必填参数: sql")
            max_rows = arguments.get("max_rows")
            if max_rows is None:
                max_rows = agent_tools.DEFAULT_SQL_ROWS
            payload = agent_tools.run_readonly_sql(db_path, arguments["sql"], max_rows=max_rows)
        elif name == "export_query_to_xlsx":
            if "sql" not in arguments:
                raise AgentToolError("缺少必填参数: sql")
            chinese_headers = arguments.get("chinese_headers")
            chinese_headers = True if chinese_headers is None else bool(chinese_headers)
            sheet_name = arguments.get("sheet_name") or "查询结果"
            max_rows = arguments.get("max_rows")
            if max_rows is None:
                max_rows = agent_tools.MAX_EXPORT_ROWS
            try:
                max_rows = int(max_rows)
            except (TypeError, ValueError) as exc:
                raise AgentToolError("max_rows 必须是整数") from exc
            payload = agent_tools.export_query_to_xlsx(
                db_path=db_path,
                data_dir=data_dir,
                sql=arguments["sql"],
                out_path=arguments.get("out_path"),
                sheet_name=sheet_name,
                chinese_headers=chinese_headers,
                max_rows=max_rows,
            )
        elif name == "list_skills":
            payload = agent_tools.list_skills()
        elif name == "get_skill":
            if "skill_id" not in arguments:
                raise AgentToolError("缺少必填参数: skill_id")
            payload = agent_tools.get_skill(str(arguments["skill_id"]))
        else:
            raise AgentToolError(f"未知工具: {name}")
        return {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
            "isError": False,
        }
    except (AgentToolError, WorkspaceStoreError) as exc:
        return {
            "content": [{"type": "text", "text": str(exc)}],
            "isError": True,
        }
    except Exception as exc:
        import traceback
        traceback.print_exc(file=sys.stderr)
        return {
            "content": [{"type": "text", "text": str(exc)}],
            "isError": True,
        }


def _handle_request(request: dict[str, Any], data_dir_override: Path | str | None) -> dict[str, Any] | None:
    has_id = "id" in request
    req_id = request.get("id")
    method = request.get("method")
    params = request.get("params")
    if params is None:
        params = {}

    if not isinstance(method, str) or not method:
        return _jsonrpc_error(req_id, ERR_INVALID_REQUEST, "Invalid Request: missing method") if has_id else None

    if not has_id:
        # Notifications (e.g., notifications/initialized) must not receive a response.
        return None

    if not isinstance(params, dict):
        return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "Invalid params: expected object")

    try:
        if method == "initialize":
            return _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": _build_instructions(),
                },
            )

        if method == "ping":
            return _jsonrpc_result(req_id, {})

        if method == "tools/list":
            return _jsonrpc_result(req_id, {"tools": TOOL_DEFINITIONS})

        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(name, str) or not name.strip():
                return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "Missing tool name")
            if not isinstance(arguments, dict):
                return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "Tool arguments must be an object")
            return _jsonrpc_result(req_id, _call_tool(name.strip(), arguments, data_dir_override))

        if method == "resources/list":
            resources = [
                {
                    "uri": f"{SKILL_URI_PREFIX}{skill['skill_id']}",
                    "name": skill["title"],
                    "description": skill["when_to_use"],
                    "mimeType": "text/markdown",
                }
                for skill in agent_tools.list_skills()
            ]
            return _jsonrpc_result(req_id, {"resources": resources})

        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str) or not uri.startswith(SKILL_URI_PREFIX):
                return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, f"不支持的资源 URI: {uri!r}")
            skill_id = uri[len(SKILL_URI_PREFIX) :].strip()
            if not skill_id:
                return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "资源 URI 缺少 skill_id")
            try:
                skill = agent_tools.get_skill(skill_id)
            except AgentToolError as exc:
                return _jsonrpc_error(req_id, ERR_RESOURCE_NOT_FOUND, str(exc))
            return _jsonrpc_result(
                req_id,
                {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "text/markdown",
                            "text": skill["content"],
                        }
                    ]
                },
            )

        if method == "prompts/list":
            prompts = [
                {
                    "name": skill["skill_id"],
                    "description": skill["when_to_use"],
                    "arguments": [
                        {
                            "name": "query",
                            "description": "分析对象或补充要求",
                            "required": False,
                        }
                    ],
                }
                for skill in agent_tools.list_skills()
            ]
            return _jsonrpc_result(req_id, {"prompts": prompts})

        if method == "prompts/get":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(name, str) or not name.strip():
                return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "Missing prompt name")
            if not isinstance(arguments, dict):
                return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "Prompt arguments must be an object")
            try:
                skill = agent_tools.get_skill(name.strip())
            except AgentToolError as exc:
                return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, str(exc))
            user_query = str(arguments.get("query") or "").strip()
            text = skill["content"]
            if user_query:
                text = f"{text}\n\n---\n\n用户分析对象/要求：{user_query}"
            return _jsonrpc_result(
                req_id,
                {
                    "description": skill["title"],
                    "messages": [
                        {
                            "role": "user",
                            "content": {"type": "text", "text": text},
                        }
                    ],
                },
            )

        return _jsonrpc_error(req_id, ERR_METHOD_NOT_FOUND, f"Method not found: {method}")
    except Exception as exc:
        print(f"[bond-observatory-mcp] unhandled error for {method}: {exc}", file=sys.stderr, flush=True)
        return _jsonrpc_error(req_id, ERR_INTERNAL, f"Internal error: {exc}")


def _write_message(out_stream: TextIO, message: dict[str, Any]) -> None:
    out_stream.write(json.dumps(message, ensure_ascii=False) + "\n")
    out_stream.flush()


def serve_stdio(
    in_stream: TextIO = sys.stdin,
    out_stream: TextIO = sys.stdout,
    data_dir_override: Path | str | None = None,
) -> None:
    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            _write_message(out_stream, _jsonrpc_error(None, ERR_PARSE, f"Parse error: {exc}"))
            continue
        if not isinstance(payload, dict):
            _write_message(out_stream, _jsonrpc_error(None, ERR_INVALID_REQUEST, "Invalid Request: expected object"))
            continue
        response = _handle_request(payload, data_dir_override=data_dir_override)
        if response is not None:
            _write_message(out_stream, response)


def main() -> int:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    serve_stdio(in_stream=sys.stdin, out_stream=sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
