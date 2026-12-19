# Bond Observatory 本地 SQLite 只读工具层与内置 Skill MCP 设计规格书

- **日期**：2026-12-19
- **适用分支**：`feat/phase2-macos-round9`
- **状态**：待审阅（已通过 `/grill-me` 需求对齐）
- **关联文档**：[看板自选方案保存与恢复设计规格书](./2026-12-19-saved-workspaces-design.md)、[GitHub Issue #2](https://github.com/jarvislee90s-dot/bond-observatory/issues/2)

---

## 一、背景与目标

用户平时使用 OpenCode / Workbuddy 等外部 Agent 开展债券投研分析，希望避免“每次导出静态 Excel 再手动喂给 AI”的割裂流程，同时也不希望强迫同事单独配置大模型 API Key 或手动往本地目录拷贝安装 Skill。

本任务交付「自包含只读 MCP 工具层」：
1. **单一 MCP 配置零门槛接入**：复用现有的 `bond-observatory-sidecar` 二进制（新增 `mcp` 子命令）提供零外部依赖的 stdio MCP Server，同事无需安装 Python 环境、无需配 API Key；
2. **数据只读安全隔离**：强制以 SQLite 只读模式（`?mode=ro`）连接当前活库（自动沿用 `BOND_OBS_DATA_DIR > storage.json > 默认目录` 解析规则），彻底杜绝 AI 误写或破坏库文件；
3. **Skill 通过 MCP 原生发现与下发**：利用 MCP `initialize` 的 `instructions` 注入 Skill 触发索引，并提供 `list_skills` / `get_skill` 工具（兼支持标准 MCP `resources` 与 `prompts`），让对面 Agent 自动知道有哪些内置 Skill、何时触发，并读取完整报告模板与作图脚本指引；
4. **联动自选方案**：通过 `list_saved_workspaces` 直接读取 A 层保存的自选方案，让 AI 按用户预设的债券篮子与观察期快速总结；
5. **未来平滑演进**：为 Issue #2 的极简终端 Harness 与桌面端内嵌对话台沉淀统一的底层工具契约。

---

## 二、运行入口与打包形态

### 1. 运行入口
- **生产 / 桌面端分发形态**：复用 PyInstaller 打包后的 `bond-observatory-sidecar` 可执行文件，新增 `mcp` 子命令启动 stdio JSON-RPC 2.0 MCP Server（标准输入输出通信，日志统一写往 `stderr` 或禁用 stdout 污染）。
- **开发期形态**：支持 `.\.venv\Scripts\python.exe -m backend.app.mcp_server` 直接启动。
- **可选命令行调试入口**：同一核心模块 `backend/app/services/agent_tools.py` 亦可被简单测试脚本调用，核心逻辑零重复。

### 2. 数据库与存储路径解析
- 严格复用 `backend/app/paths.py:get_data_dir()`（`BOND_OBS_DATA_DIR` > `storage.json` > 默认目录），确保用户在「设置 → 本地数据库」迁移存储目录后，MCP 自动连向新目录，无需修改 MCP 配置。
- 每次查询前动态解析或校验当前 `observatory_v2.sqlite` 路径与只读连接，不持有长写锁，不干扰桌面端 Sidecar 的 WAL 正常写入。

### 3. 设置页一键接入体验
- 在「设置」页新增「**AI / MCP 只读接入**」卡片：
  - 展示当前解析到的 Sidecar 可执行文件路径与只读数据库路径；
  - 提供「**一键复制 OpenCode MCP 配置**」（生成标准 `mcp` JSON 片段，含 `command` 与 `args: ["mcp"]`）及简要接入说明。

---

## 三、内置 Skill 注册与发现机制（免本地安装）

为了做到「对端 Agent 只配一个 MCP，就能发现软件内置的所有 Skill、知道何时触发、并按固定模板输出报告/图表」，采用三层协同机制：

1. **握手即注入触发索引（`initialize.instructions`）**：
   - MCP Server 在握手返回的 `instructions` 中附带精简的 **Skill 触发索引表**（仅含 `skill_id`、一句话用途、触发时机）与核心口径铁律（如：`outstanding_wan` 单位为万元、`YTM` 与 `YTE` 禁止混算、`wind_interbank_daily.fetch_status='NO_TRADE'` 代表确认无成交）。
2. **通用工具发现（`list_skills` / `get_skill`）**：
   - 考虑到不同 MCP 客户端（如 OpenCode / Workbuddy）对 `resources`/`prompts` 协议的支持深度不一，将 Skill 检索直接暴露为标准 MCP Tool，确保任何支持 Tool Calling 的 Agent 都能 100% 稳定触发。
3. **标准 MCP `resources` 与 `prompts` 同步暴露**：
   - 同步实现 `resources/list`、`resources/read`（URI 如 `bond-observatory://skills/<skill_id>`）与 `prompts/list`、`prompts/get`，兼容支持原生提示词菜单的客户端。

### 首期内置 Skill 清单（存于 `backend/resources/skills/` Markdown + 模板）
1. `bond_liquidity_review`（**单券/多券量价与流动性复盘**）：触发条件为分析成交放量、换手率、价格中枢或筹码分布；内置 SQL 模板与口径检查清单（区分 DM 逐笔、DM 交易所日频、Wind 银行间日频，自动剔除 `NO_TRADE` 空值干扰）。
2. `credit_spread_comparison`（**同主体/多券收益率与利差对比**）：触发条件为比较主体内多只债券或与中债基准曲线利差；内置 `YTM`/`YTE` 分离、残存期限匹配基准曲线 SQL 模板。
3. `workspace_quick_brief`（**自选方案快速总结与报告生成**）：触发条件为用户要求总结某个已保存自选方案；引导先调用 `list_saved_workspaces`，再按方案内的券码与区间批量拉数并按固定 Markdown/HTML 结构输出投研纪要。

> **扩展性约定**：后续新增数据源或新增投研报告 Skill，只需在 `backend/resources/skills/` 增加对应 `.md` 模板（或在 `agent_tools.py` 注册新工具与字典条目），无需修改桌面端 UI 或 Rust 代码。

---

## 四、MCP 工具清单与安全边界

### 1. 工具契约（共 7 个只读/导出工具）

| 工具名 | 输入参数 | 输出内容 | 说明 |
| :--- | :--- | :--- | :--- |
| `list_tables` | 无 | 每张业务表的英文名、中文名、默认数据源、当前行数 | 复用 `TABLE_DICTIONARY` 与实时 `COUNT(*)` |
| `get_schema_dictionary` | `tables?: string[]` | 字段英文名、中文名、单位、主外键说明、口径警告 | 缺省返回全部 9 张业务表字典 |
| `list_saved_workspaces` | `query?: string` | 已保存自选方案列表（`id`, `name`, `note`, `pinned`, `updatedAt`, `summary`, `snapshot`） | 直接读取 `data_dir/saved_workspaces.json`（只读） |
| `run_readonly_sql` | `sql: string`, `max_rows?: int`（默认 `200`，上限 `1000`） | `columns`, `rows`, `row_count`, `truncated`, `elapsed_ms` | 仅允许单条只读查询 |
| `export_query_to_xlsx` | `sql: string`, `out_path?: string`, `sheet_name?: string`, `chinese_headers?: bool`（默认 `true`） | `file_path`, `row_count`, `columns` | 执行只读查询并将结果写为 `.xlsx`；默认输出到受控导出目录（或用户指定合法路径） |
| `list_skills` | 无 | 所有内置 Skill 的 `skill_id`, `title`, `when_to_use`, `tags` | 方便 Agent 浏览可用分析工作流 |
| `get_skill` | `skill_id: string` | Skill 完整正文（步骤指引、SQL 模板、输出格式规范/HTML 模板） | Agent 命中触发条件后按需拉取 |

### 2. 只读 SQL 安全护栏（`run_readonly_sql` 与 `export_query_to_xlsx` 共用）
1. **内核级只读连接**：使用 `sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)` 打开，并设置 `PRAGMA query_only = ON`；
2. **语句白名单校验**：剥离首尾空白与注释后，仅允许以 `SELECT` 或 `WITH` 开头，且通过 SQLite `set_authorizer`（只允许 `SQLITE_SELECT` / `SQLITE_READ` / `SQLITE_FUNCTION`，拒绝 `INSERT`、`UPDATE`、`DELETE`、`DROP`、`ALTER`、`ATTACH`、`DETACH`、`PRAGMA` 写操作、多语句分号拼接）；
3. **系统表隔离**：`set_authorizer` 或表名检查拒绝访问 `import_plans`、`import_plan_items` 等内部任务调度表（仅开放 9 张业务表及 `schema_meta` 只读）；
4. **资源保护**：强制 `max_rows` 上限（`1000` 行）与查询超时（默认 `5000ms`，通过 `sqlite3` progress handler 中断超时查询），防止笛卡尔积拖死本地进程；
5. **导出路径安全**：`export_query_to_xlsx` 仅允许写入 `.xlsx` 后缀文件；缺省保存至 `<data_dir>/exports/` 目录并返回绝对路径。

---

## 五、模块划分与测试验收清单

### 1. 代码模块划分
- **核心只读工具层**：`backend/app/services/agent_tools.py`（只读连接、authorizer 守卫、超时控制、字典与自选方案读取、Skill 加载、Excel 结果导出）；
- **内置 Skill 目录**：`backend/resources/skills/*.md`（YAML frontmatter 元数据 + 完整方法与报告模板）；
- **零依赖 stdio MCP Server**：`backend/app/mcp_server.py`（实现 JSON-RPC 2.0 `initialize`、`tools/list`、`tools/call`、`resources/list`、`resources/read`、`prompts/list`、`prompts/get`）；
- **Sidecar 入口联动**：`backend/sidecar_entry.py`（检测 `sys.argv[1] == "mcp"` 时转入 MCP stdio 模式）；
- **打包与设置页**：`backend/bond_observatory_sidecar.spec` 收纳 `backend/app/skills` 数据文件；`backend/app/routers/system.py`（或 `/api/settings/status`）附带 `mcpCommand`；`site/app/src/pages/SettingsPage.jsx` 增加「AI / MCP 只读接入」配置复制卡片。

### 2. 测试验收清单
- **核心工具与安全单测**（`tests/backend/test_agent_tools.py`）：
  - `list_tables` 与 `get_schema_dictionary` 返回完整中英字段、单位与数据源；
  - `list_saved_workspaces` 正确读取并按关键词过滤自选方案；
  - `run_readonly_sql` 正常执行 `SELECT`/`WITH`，并严格拦截 `INSERT`/`UPDATE`/`DELETE`/`DROP`/`ATTACH`/多语句注入/超行截断/超长执行；
  - `export_query_to_xlsx` 输出有效 `.xlsx` 并支持中文表头；
  - `list_skills` / `get_skill` 正确解析全部内置 Skill，缺失 ID 返回结构化错误。
- **MCP 协议端到端单测**（`tests/backend/test_mcp_server.py`）：
  - 通过内存流/子进程模拟 stdio JSON-RPC 会话：验证 `initialize`（含 `instructions` 触发索引）、`tools/list`、`tools/call`、`resources/list`、`resources/read`、`prompts/list`、`prompts/get` 全链路协议兼容。
- **打包验证**：确认 `bond_observatory_sidecar.spec` 打包后运行 `bond-observatory-sidecar.exe mcp` 可正常响应 `initialize` 握手并找到内置 Skill。
