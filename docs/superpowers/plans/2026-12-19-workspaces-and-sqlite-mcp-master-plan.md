# Bond Observatory 自选方案 + 只读 SQLite MCP 长程执行计划（Phase A → Gate A → Phase B → Gate B）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver Phase A (Saved Workspaces with cross-tab capture/restore, management page, migration sync, and JSON share) gated by an independent Subagent Acceptance Review, followed by Phase B (Read-Only SQLite MCP Server with zero-install built-in Skill Registry, Sidecar `mcp` subcommand, and Settings one-click OpenCode config) gated by a second independent Subagent Acceptance Review.

**Architecture:** Phase A persists workspace presets atomically in `data_dir/saved_workspaces.json` without bumping SQLite `SCHEMA_VERSION = 2` and adds `"saved_workspaces.json"` to `src-tauri/src/storage.rs:OPTIONAL_SYNC_FILES`. Phase B implements a read-only SQLite tool layer (`backend/app/services/agent_tools.py`) and zero-dependency stdio MCP Server (`backend/app/mcp_server.py`) reading built-in Skill playbooks from `backend/resources/skills/*.md` via `paths.py:resolve_resource_path("skills")`, and exposes a `mcp` subcommand in `backend/sidecar_entry.py` so colleagues can connect OpenCode without Python or API keys.

**Tech Stack:** Python 3.12 (FastAPI, Pydantic v2, stdlib `sqlite3`, `openpyxl`), React 19 + Vite, Node built-in test runner (`node --test`), Rust Tauri v2, PyInstaller.

---

## 长程无人值守执行协议（Autonomous Execution Protocol）

1. **严格分阶段推进**：按顺序完成 **Phase A（Task A1–A6）** → **Gate A 独立验收** → **Phase B（Task B1–B4）** → **Gate B 独立验收**。
2. **Gate A 门禁规则**：Task A6 完成后，必须派发独立只读验收子代理对照 [2026-12-19-saved-workspaces-design.md](file:///e:/LLMproject/Github/bond-observatory/docs/superpowers/specs/2026-12-19-saved-workspaces-design.md) 逐条核对需求、检查测试结果与前端构建。仅当子代理明确给出 `PASS` 后才可进入 Phase B；若为 `FAIL`，先修完缺陷并重跑 Gate A 直到 `PASS`。
3. **Gate B 门禁规则**：Task B4 完成后，必须派发独立只读验收子代理对照 [2026-12-19-sqlite-mcp-tools-design.md](file:///e:/LLMproject/Github/bond-observatory/docs/superpowers/specs/2026-12-19-sqlite-mcp-tools-design.md) 逐条核对、验证全量测试 + `build:local` + stdio MCP 冒烟测试。仅当明确给出 `PASS` 后才可收尾。
4. **Sidecar 打包检查**：收尾前检查是否存在正在运行且占用 `src-tauri/binaries/bond-observatory-sidecar-*.exe` 的桌面端进程；若无锁定则执行 `npm run sidecar:build` 并对打包产物跑一次 `mcp` `initialize` 握手冒烟测试；若被用户打开的窗口占用，不得强行杀用户进程，在最终报告中明确说明需重启桌面端后重编 Sidecar。
5. **代码质量铁律**：
   - 每个任务严格走 TDD：**写失败测试 → 运行确认失败 → 写最小实现 → 运行确认通过 → 提交**。
   - 不得破坏已有无关注释、docstring、SQLite `SCHEMA_VERSION = 2` 与已有接口契约。

---

## 文件清单（File Map）

### Phase A：看板自选方案保存与恢复
- **Create:** `backend/app/services/workspace_store.py` — `saved_workspaces.json` 线程安全原子读写、`WorkspaceRecord` 校验、排序、单方案 JSON 导入校验
- **Create:** `backend/app/routers/workspaces.py` — `/api/workspaces` REST 路由（`GET` / `POST` / `PUT` / `DELETE` / `POST /import`）
- **Create:** `tests/backend/test_workspaces.py` — 后端存储与 API 单测
- **Modify:** `backend/app/main.py` — 挂载 `workspaces.router`，并在 `CORSMiddleware.allow_methods` 中补充 `"PUT"`
- **Modify:** `src-tauri/src/storage.rs` — 将 `"saved_workspaces.json"` 加入 `OPTIONAL_SYNC_FILES` 并扩展迁移单测
- **Create:** `site/app/src/content/shared/observatory/workspacePreset.js` — 纯函数：快照组装、部分子页恢复合并、缺失券级联清洗、`landingRoute` 回退、关键词检索、JSON 导出封装与导入校验
- **Create:** `site/app/src/content/shared/observatory/workspacePreset.test.mjs` — 前端纯函数单测
- **Modify:** `site/app/src/adapters/localApiAdapter.js` — 暴露 `listWorkspaces` / `createWorkspace` / `updateWorkspace` / `deleteWorkspace` / `importWorkspace`
- **Modify:** `site/app/src/content/shared/observatory/ComparePanel.jsx` — 暴露可选只读采集 getter 与受控恢复 prop
- **Modify:** `site/app/src/content/shared/observatory/Observatory.jsx` — 暴露只读采集 getter 与受控恢复 prop（未含 `market` 时重置为默认）
- **Modify:** `site/app/src/content/shared/observatory/ChipsPanel.jsx` — 暴露只读采集 getter 与受控恢复 prop（未含 `chips` 时重置为默认）
- **Modify:** `site/app/src/content/dashboard/DashboardContent.jsx` — 统一采集/恢复、顶部「保存快照」按钮与当前方案徽章、缺失券提示横幅
- **Create:** `site/app/src/components/SaveWorkspaceModal.jsx` — 保存快照弹窗（覆盖更新/另存为、名称、注释、子页勾选、摘要预览）
- **Create:** `site/app/src/pages/WorkspacesPage.jsx` — 独立「自选方案」管理页（搜索、置顶、加载、编辑、复制、导出/导入 JSON、二次确认删除）
- **Modify:** `site/app/src/shell/DesktopShell.jsx` — 左侧导航新增 `['workspaces', '自选方案']`，串联加载方案回跳看板

### Phase B：本地 SQLite 只读工具层与内置 Skill MCP
- **Create:** `backend/resources/skills/bond_liquidity_review.md` — 量价与流动性复盘 Skill 模板
- **Create:** `backend/resources/skills/credit_spread_comparison.md` — 同主体/多券收益率与利差对比 Skill 模板
- **Create:** `backend/resources/skills/workspace_quick_brief.md` — 自选方案快速总结与报告生成 Skill 模板
- **Create:** `backend/app/services/agent_tools.py` — 7 个只读/导出核心工具与 SQLite `authorizer` / 超时护栏
- **Create:** `tests/backend/test_agent_tools.py` — 核心工具与 SQL 安全护栏单测
- **Create:** `backend/app/mcp_server.py` — 零依赖 stdio JSON-RPC 2.0 MCP Server（tools + resources + prompts + initialize instructions）
- **Create:** `tests/backend/test_mcp_server.py` — MCP 协议端到端会话与子进程 stdio 测试
- **Modify:** `backend/sidecar_entry.py` — 识别 `sys.argv[1] == "mcp"` 进入 stdio MCP 模式
- **Modify:** `backend/bond_observatory_sidecar.spec` — 将 `resources/skills/*.md` 纳入 `datas`，补充新模块 `hiddenimports`
- **Modify:** `backend/app/routers/system.py` — `/api/settings/status` 返回 `mcp` 接入元数据
- **Modify:** `site/app/src/pages/SettingsPage.jsx` — 新增「AI / MCP 只读接入」配置与一键复制卡片

---

## Phase A：看板自选方案保存与恢复

### Task A1: 后端自选方案存储层 `workspace_store.py`

**Files:**
- Create: `backend/app/services/workspace_store.py`
- Create: `tests/backend/test_workspaces.py`

- [ ] **Step 1: 编写存储层失败单测（空目录、CRUD、置顶排序、原子写、损坏文件拒绝静默覆盖、JSON 导入校验）**

在 `tests/backend/test_workspaces.py` 写入：
```python
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.db.connection import init_database
from backend.app.services.workspace_store import (
    WorkspaceStoreError,
    create_workspace,
    delete_workspace,
    import_workspace_json,
    list_workspaces,
    update_workspace,
)


def _sample_payload(name: str = "横琴短久期", note: str = "观察成交放量") -> dict:
    return {
        "name": name,
        "note": note,
        "sections": ["config", "market", "chips"],
        "landingRoute": "market",
        "summary": {
            "bondCount": 2,
            "curveCount": 1,
            "bondCodesPreview": ["102381742.IB", "012680492.IB"],
            "dateRange": {"start": "2026-09-17", "end": "2026-12-17"},
            "chipGroupCount": 1,
            "legendGroupCount": 1,
        },
        "snapshot": {
            "config": {
                "ids": ["102381742.IB", "012680492.IB", "curve:1232@3.0Y"],
                "hidden": [],
                "start": "2026-09-17",
                "end": "2026-12-17",
            },
            "market": {"market": {"metric": "yield", "mode": "median"}},
            "chips": {"mode": "single", "selected": "102381742.IB", "groups": []},
        },
    }


def test_workspace_store_empty_crud_pin_sort_and_corrupt_guard(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    assert list_workspaces(data_dir) == []

    first = create_workspace(data_dir, _sample_payload("方案一", "注释一"))
    second = create_workspace(data_dir, _sample_payload("方案二", "注释二"))
    assert [item["name"] for item in list_workspaces(data_dir)] == ["方案二", "方案一"]

    # 置顶第一个方案后应排最前
    pinned = update_workspace(data_dir, first["id"], {"pinned": True, "note": "已更新注释"})
    assert pinned["pinned"] is True
    assert pinned["note"] == "已更新注释"
    assert [item["id"] for item in list_workspaces(data_dir)] == [first["id"], second["id"]]

    # 删除第二个
    delete_workspace(data_dir, second["id"])
    assert [item["id"] for item in list_workspaces(data_dir)] == [first["id"]]

    # 文件损坏时必须显式抛错且不覆盖原文件
    store_file = data_dir / "saved_workspaces.json"
    store_file.write_text("{corrupt json", encoding="utf-8")
    with pytest.raises(WorkspaceStoreError):
        list_workspaces(data_dir)
    assert store_file.read_text(encoding="utf-8") == "{corrupt json"


def test_workspace_store_import_validation(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    envelope = {
        "format": "bond_observatory_workspace",
        "version": 1,
        "exportedAt": "2026-12-19T02:00:00Z",
        "workspace": {**_sample_payload("同事分享方案"), "id": "foreign-id-123"},
    }
    imported = import_workspace_json(data_dir, json.dumps(envelope).encode("utf-8"))
    assert imported["name"] == "同事分享方案"
    assert imported["id"] != "foreign-id-123"
    assert imported["pinned"] is False

    bad_format = {**envelope, "format": "wrong_format"}
    with pytest.raises(WorkspaceStoreError):
        import_workspace_json(data_dir, json.dumps(bad_format).encode("utf-8"))

    empty_name = {**envelope, "workspace": {**_sample_payload("   ")}}
    with pytest.raises(WorkspaceStoreError):
        import_workspace_json(data_dir, json.dumps(empty_name).encode("utf-8"))

    missing_config = {**envelope, "workspace": {**_sample_payload(), "snapshot": {}}}
    with pytest.raises(WorkspaceStoreError):
        import_workspace_json(data_dir, json.dumps(missing_config).encode("utf-8"))
```

- [ ] **Step 2: 运行测试确认失败**

Run: `.\.venv\Scripts\python.exe -m pytest tests/backend/test_workspaces.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'backend.app.services.workspace_store'`)

- [ ] **Step 3: 实现 `backend/app/services/workspace_store.py`**

关键设计：
- 常量：`WORKSPACES_FILENAME = "saved_workspaces.json"`、`MAX_IMPORT_BYTES = 2 * 1024 * 1024`、`EXPORT_FORMAT = "bond_observatory_workspace"`。
- 异常：`WorkspaceStoreError(ValueError)` 与 `WorkspaceNotFoundError(LookupError)`。
- 使用 Pydantic `BaseModel` 校验：`name`（去首尾空白 `1..80` 字符）、`note`（`<= 1000` 字符）、`sections`（至少含 `"config"` 且仅限 `{"config", "market", "chips"}`）、`landingRoute`（`{"config", "market", "chips"}`）、`snapshot.config` 必填且含 `ids`/`hidden`/`start`/`end`。
- 模块级 `threading.RLock()` 保护读写，写入通过 `.tmp` + `os.replace()` 原子替换。
- 读取时若 `saved_workspaces.json` 不存在返回 `[]`；若 JSON 解析失败或结构非 `{"version": 1, "items": [...]}` 直接抛 `WorkspaceStoreError`，绝不静默清空原文件。
- `list_workspaces` 排序键：`key=lambda item: (0 if item.get("pinned") else 1, item.get("updatedAt", ""))` 配合置顶与倒序要求：严格实现为先拆 `pinned` True/False，各自按 `updatedAt` 倒序后拼接。

- [ ] **Step 4: 运行测试确认通过**

Run: `.\.venv\Scripts\python.exe -m pytest tests/backend/test_workspaces.py -v`
Expected: `2 passed`

- [ ] **Step 5: 提交 Task A1**

```bash
git add backend/app/services/workspace_store.py tests/backend/test_workspaces.py
git commit -m "feat(workspaces): add atomic saved_workspaces.json store and tests"
```

---

### Task A2: 后端 REST 路由 `workspaces.py` 与 `CORSMiddleware` 放行 `PUT`

**Files:**
- Create: `backend/app/routers/workspaces.py`
- Modify: `backend/app/main.py:75-95`
- Modify: `tests/backend/test_workspaces.py`

- [ ] **Step 1: 在 `tests/backend/test_workspaces.py` 补充 FastAPI `TestClient` 端到端路由测试**

覆盖：
- `GET /api/workspaces` 返回 `{"items": []}`；
- `POST /api/workspaces` 返回 `200` 及生成的 `id`；
- `PUT /api/workspaces/{id}` 支持更新 `name` / `note` / `pinned` / `snapshot`（缺失 ID 返回 `404`）；
- `POST /api/workspaces/import` 上传单方案 JSON（合法返回 `200`，非法返回 `400`，超 `2 MiB` 返回 `413`）；
- `DELETE /api/workspaces/{id}` 删除后 `GET` 为空。

- [ ] **Step 2: 运行 API 测试确认失败**

Run: `.\.venv\Scripts\python.exe -m pytest tests/backend/test_workspaces.py -v`
Expected: FAIL (`workspaces` router 未挂载)

- [ ] **Step 3: 创建 `backend/app/routers/workspaces.py` 并修改 `backend/app/main.py`**

在 `backend/app/routers/workspaces.py` 定义：
- `router = APIRouter(prefix="/api/workspaces")`
- `GET ""` → `{"items": list_workspaces(_data_dir(request))}`
- `POST ""` → 调用 `create_workspace`，捕获 `WorkspaceStoreError` 转 `HTTPException(400, ...)`
- `PUT "/{workspace_id}"` → 调用 `update_workspace`，捕获 `WorkspaceNotFoundError` → `404`，`WorkspaceStoreError` → `400`
- `DELETE "/{workspace_id}"` → 调用 `delete_workspace`，捕获 `WorkspaceNotFoundError` → `404`
- `POST "/import"` → `UploadFile` 分块读取校验不超过 `MAX_IMPORT_BYTES`（超限返回 `413`），调用 `import_workspace_json`

在 `backend/app/main.py`：
1. 将 `allow_methods=["GET", "POST", "DELETE", "OPTIONS"]` 改为 `allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"]`（否则桌面端跨域 `PUT /api/workspaces/{id}` 预检会被拦）；
2. 导入并挂载 `workspaces.router`。

- [ ] **Step 4: 运行后端测试验证通过**

Run: `.\.venv\Scripts\python.exe -m pytest tests/backend/test_workspaces.py -v`
Expected: 全部 `PASSED`

- [ ] **Step 5: 提交 Task A2**

```bash
git add backend/app/routers/workspaces.py backend/app/main.py tests/backend/test_workspaces.py
git commit -m "feat(workspaces): add /api/workspaces REST router and allow CORS PUT"
```

---

### Task A3: Rust 目录迁移联动 `saved_workspaces.json`

**Files:**
- Modify: `src-tauri/src/storage.rs:16-22,740-820`

- [ ] **Step 1: 在 `src-tauri/src/storage.rs` 扩展 `mode_detection_and_sha256_migration` 单测断言**

在测试源目录写入 `saved_workspaces.json`（含样本 JSON），断言迁移完成后目标目录存在内容一致的 `saved_workspaces.json`。

- [ ] **Step 2: 运行 Rust 测试确认新断言失败**

Run: `cargo test --manifest-path src-tauri/Cargo.toml`
Expected: FAIL (`saved_workspaces.json` 尚未在 `OPTIONAL_SYNC_FILES` 中)

- [ ] **Step 3: 将 `"saved_workspaces.json"` 加入 `src-tauri/src/storage.rs:OPTIONAL_SYNC_FILES`**

```rust
pub const OPTIONAL_SYNC_FILES: &[&str] = &[
    "dm.key",
    "dm_credentials.enc",
    "dm_session.enc",
    "saved_workspaces.json",
    ".observatory-cold-start.json",
];
```

- [ ] **Step 4: 运行 Rust 测试确认通过**

Run: `cargo test --manifest-path src-tauri/Cargo.toml`
Expected: `4 passed; 0 failed`

- [ ] **Step 5: 提交 Task A3**

```bash
git add src-tauri/src/storage.rs
git commit -m "feat(storage): include saved_workspaces.json in storage migration sync"
```

---

### Task A4: 前端纯函数模型 `workspacePreset.js` 与单测

**Files:**
- Create: `site/app/src/content/shared/observatory/workspacePreset.js`
- Create: `site/app/src/content/shared/observatory/workspacePreset.test.mjs`

- [ ] **Step 1: 编写 `workspacePreset.test.mjs` 失败单测**

测试覆盖：
1. `buildWorkspacePayload`：按勾选 `sections` 裁剪 `snapshot`，自动生成 `summary`（`bondCount`, `curveCount`, `bondCodesPreview`, `dateRange`, `chipGroupCount`, `legendGroupCount`）。
2. `sanitizeWorkspaceSnapshot`：已知本地库债券集合为 `['102381742.IB']`、曲线为 `['curve:1232@3.0Y']` 时，自动从 `config.ids`、`hidden`、`market.legendDefinitions`、`market.compare`（`a`/`selected`/`left`/`right`）、`chips.selected`、`chips.groups[*].ids` 中剔除已删除债券 `012680492.IB`，并返回 `missingBondIds: ['012680492.IB']`。
3. `resolveLandingRoute`：若 `landingRoute` 在 `sections` 内返回它；否则按 `market` > `chips` > `config` 回退。
4. `filterWorkspaces`：按名称、注释或 `summary.bondCodesPreview`（不区分大小写）过滤。
5. `wrapWorkspaceExport` / `parseWorkspaceImport`：校验封装格式与版本号。

- [ ] **Step 2: 运行测试确认失败**

Run: `node --test site/app/src/content/shared/observatory/workspacePreset.test.mjs`
Expected: FAIL (`ERR_MODULE_NOT_FOUND`)

- [ ] **Step 3: 实现 `site/app/src/content/shared/observatory/workspacePreset.js`**

导出纯函数：`buildWorkspacePayload`、`sanitizeWorkspaceSnapshot`、`resolveLandingRoute`、`filterWorkspaces`、`wrapWorkspaceExport`、`parseWorkspaceImport`、`SECTION_LABELS`。

- [ ] **Step 4: 运行测试确认通过**

Run: `node --test site/app/src/content/shared/observatory/workspacePreset.test.mjs`
Expected: 全部 PASS

- [ ] **Step 5: 提交 Task A4**

```bash
git add site/app/src/content/shared/observatory/workspacePreset.js site/app/src/content/shared/observatory/workspacePreset.test.mjs
git commit -m "feat(workspaces): add pure workspace preset builder, sanitizer, and unit tests"
```

---

### Task A5: 看板跨子页采集/恢复与「保存快照」弹窗

**Files:**
- Modify: `site/app/src/adapters/localApiAdapter.js`
- Modify: `site/app/src/content/shared/observatory/ComparePanel.jsx`
- Modify: `site/app/src/content/shared/observatory/Observatory.jsx`
- Modify: `site/app/src/content/shared/observatory/ChipsPanel.jsx`
- Modify: `site/app/src/content/dashboard/DashboardContent.jsx`
- Create: `site/app/src/components/SaveWorkspaceModal.jsx`

- [ ] **Step 1: 在 `localApiAdapter.js` 增加方案接口封装**
  - `listWorkspaces: () => request('/api/workspaces')`
  - `createWorkspace: payload => request('/api/workspaces', { method: 'POST', body: payload })`
  - `updateWorkspace: (id, payload) => request(\`/api/workspaces/${encodeURIComponent(id)}\`, { method: 'PUT', body: payload })`
  - `deleteWorkspace: id => request(\`/api/workspaces/${encodeURIComponent(id)}\`, { method: 'DELETE' })`
  - `importWorkspace: file => { const body = new FormData(); body.append('file', file); return request('/api/workspaces/import', { method: 'POST', body }); }`
- [ ] **Step 2: 为 `ComparePanel.jsx`、`Observatory.jsx`、`ChipsPanel.jsx` 增加受控采集与恢复通道**
  - `ComparePanel` 接收 `stateRef` 与 `restoreSignal`（`{ key, value }`），支持同步读出 `{ open, date, a, selected, metric, left, right, advancedOpen }` 与恢复/重置默认值。
  - `Observatory` 接收 `stateRef` 与 `restoreSignal`，支持同步读出行情全状态（含 `compare`）与恢复；当恢复载荷未含 `market` 时重置为默认状态。
  - `ChipsPanel` 接收 `stateRef` 与 `restoreSignal`，支持同步读出 `{ mode, selected, width, colorMode, focusMode, singleWindow, groups, comparisonWindow }` 与恢复；当恢复载荷未含 `chips` 时重置为默认状态。
- [ ] **Step 3: 创建 `site/app/src/components/SaveWorkspaceModal.jsx`**
  - 当 `activeWorkspace` 存在时提供单选：`覆盖更新当前方案` / `另存为新方案`。
  - 方案名称（必填 1–80 字）、注释（选填 <= 1000 字）、子页复选框（`公共配置` 锁定勾选，`行情比较` / `筹码分布` 默认勾选可取消）、保存摘要预览。
- [ ] **Step 4: 在 `DashboardContent.jsx` 接入采集、恢复、缺失券横幅与顶部「保存快照」栏**
  - 顶部 `.bo-topics` 右侧放置「当前方案徽章（如有）」与「**保存快照**」按钮。
  - 接收 `pendingWorkspace` + `onWorkspaceConsumed`（来自 `DesktopShell`）：当外部传入要加载的方案时，对照 `adapter.getBasket` / `meta.curveItems` 检查本地存活债券并调用 `sanitizeWorkspaceSnapshot`，应用 `config`、`market`、`chips`、跳转到 `resolveLandingRoute`，若有缺失券则展示提示横幅。
- [ ] **Step 5: 构建验证**

Run: `npm --prefix site/app run build:local`
Expected: 构建成功（exit 0）

- [ ] **Step 6: 提交 Task A5**

```bash
git add site/app/src/adapters/localApiAdapter.js site/app/src/content/shared/observatory/ComparePanel.jsx site/app/src/content/shared/observatory/Observatory.jsx site/app/src/content/shared/observatory/ChipsPanel.jsx site/app/src/content/dashboard/DashboardContent.jsx site/app/src/components/SaveWorkspaceModal.jsx
git commit -m "feat(workspaces): wire cross-tab snapshot capture, restore, and save modal"
```

---

### Task A6: 「自选方案」管理页 `WorkspacesPage.jsx` 与主导航接入

**Files:**
- Create: `site/app/src/pages/WorkspacesPage.jsx`
- Modify: `site/app/src/shell/DesktopShell.jsx`

- [ ] **Step 1: 实现 `site/app/src/pages/WorkspacesPage.jsx`**
  - 搜索框（实时调用 `filterWorkspaces`）、导入方案 JSON 按钮（支持 `.json`）。
  - 卡片列表展示：置顶徽章、方案名称、子页标签（`公共配置`/`行情比较`/`筹码分布`）、保存时间（`updatedAt` 本地格式化 + `title` 悬浮显示 `createdAt`）、注释正文、摘要（券数/曲线数、日期区间、筹码/图例分组数）。
  - 卡片操作：
    - **加载至看板**：调用 `onLoadWorkspace(workspace)` 切回 `dashboard`；
    - **置顶 / 取消置顶**：调用 `adapter.updateWorkspace(id, { pinned: !item.pinned })`；
    - **编辑**：弹窗修改 `name` 与 `note` 后调用 `adapter.updateWorkspace`；
    - **复制**：调用 `adapter.createWorkspace`（名称追加 `（副本）`）；
    - **导出 JSON**：调用 `wrapWorkspaceExport(item)` 生成 Blob，复用 `adapter.saveExportFile`（桌面端原生另存为并提示路径 +「打开所在文件夹」，Web 端回退 `<a download>`）；
    - **删除**：内联/弹窗二次确认后调用 `adapter.deleteWorkspace`。
- [ ] **Step 2: 在 `DesktopShell.jsx` 接入导航与跨页加载**
  - `NAV` 调整为 `[['dashboard','分析看板'],['workspaces','自选方案'],['import','数据导入'],['dataset','数据集浏览器'],['settings','设置']]`。
  - 维护 `pendingWorkspace` 状态：在 `WorkspacesPage` 点击加载时设置 `pendingWorkspace` 并 `setPage('dashboard')`。
- [ ] **Step 3: 运行前端构建与全量前端纯函数测试**

Run: `npm --prefix site/app run build:local`
Expected: 构建成功（exit 0）
Run: `node --test site/app/src/content/shared/observatory/*.test.mjs`
Expected: 全部 PASS

- [ ] **Step 4: 提交 Task A6**

```bash
git add site/app/src/pages/WorkspacesPage.jsx site/app/src/shell/DesktopShell.jsx
git commit -m "feat(workspaces): add WorkspacesPage management view and sidebar nav entry"
```

---

### Gate A：Phase A 独立子代理验收关卡（Subagent Acceptance Checkpoint）

- [ ] **Step 1: 派发独立 `research` 子代理对 Phase A 做全量验收**
  - 验收子代理必须对照 [2026-12-19-saved-workspaces-design.md](file:///e:/LLMproject/Github/bond-observatory/docs/superpowers/specs/2026-12-19-saved-workspaces-design.md) 逐条核查：
    1. `saved_workspaces.json` 原子读写、置顶排序、损坏文件不静默覆盖、JSON 导入校验；
    2. `CORSMiddleware` 放行 `PUT` 与 `/api/workspaces` 全接口；
    3. `src-tauri/src/storage.rs` 的 `OPTIONAL_SYNC_FILES` 包含 `saved_workspaces.json`；
    4. 看板顶部「保存快照」弹窗、部分子页恢复、缺失券级联清洗与提示横幅；
    5. 「自选方案」独立页面全部操作（加载/置顶/编辑/复制/导出 JSON/导入 JSON/删除）。
  - 验收子代理必须实跑并确认通过：
    - `.\.venv\Scripts\python.exe -m pytest tests/backend/test_workspaces.py -v`
    - `node --test site/app/src/content/shared/observatory/workspacePreset.test.mjs`
    - `cargo test --manifest-path src-tauri/Cargo.toml`
    - `npm --prefix site/app run build:local`
- [ ] **Step 2: 若子代理返回 `FAIL`，修复全部问题并重新运行 Gate A 直到明确 `PASS`；确认 `PASS` 后再进入 Phase B**

---

## Phase B：本地 SQLite 只读工具层与内置 Skill MCP

### Task B1: 创建内置 Skill Markdown 模板库

**Files:**
- Create: `backend/resources/skills/bond_liquidity_review.md`
- Create: `backend/resources/skills/credit_spread_comparison.md`
- Create: `backend/resources/skills/workspace_quick_brief.md`

- [ ] **Step 1: 创建 3 份结构化 Skill 文件**

每份文件顶部采用统一 Frontmatter：
```markdown
---
skill_id: bond_liquidity_review
title: 单券/多券量价与流动性复盘
when_to_use: 当用户要求分析单只或多只债券的成交活跃度、放量情况、换手率、净价走势或筹码集中区间时使用。
tags: liquidity, volume, turnover, chips
---
```
正文包含：
1. **适用数据源与表关系**（明确 `dm_trades`、`dm_exchange_daily`、`wind_interbank_daily`、`historical_outstanding`）；
2. **口径铁律**（`outstanding_wan` 单位为万元；`wind_interbank_daily.fetch_status = 'NO_TRADE'` 时成交价量字段必为 `NULL` 不可当 0 参与均值计算；`dm_trades` 需区分 `YTM` / `YTE`）；
3. **标准 SQL 查询模板**（直接可交给 `run_readonly_sql` 执行）；
4. **标准报告输出结构**（关键指标表 + 成交异动日归纳 + 口径与数据覆盖度说明）。

同样标准编写 `credit_spread_comparison.md`（同主体/多券 `YTM`/`YTE` 与 `benchmark_curves` 利差对比）与 `workspace_quick_brief.md`（先调 `list_saved_workspaces`，提取目标方案的 `ids` 与日期区间批量拉数生成投研纪要）。

- [ ] **Step 2: 提交 Task B1**

```bash
git add backend/resources/skills/
git commit -m "feat(mcp): add built-in bond analysis Skill playbooks"
```

---

### Task B2: 核心只读工具层 `agent_tools.py` 与安全护栏测试

**Files:**
- Create: `backend/app/services/agent_tools.py`
- Create: `tests/backend/test_agent_tools.py`

- [ ] **Step 1: 编写 `tests/backend/test_agent_tools.py` 失败单测**

覆盖：
1. `list_tables(db_path)`：返回 9 张业务表的英文名、中文名、默认数据源、实时行数（不包含 `import_plans` / `import_plan_items`）。
2. `get_schema_dictionary(tables=None)`：复用 `package_io.TABLE_DICTIONARY`，包含字段中英文、单位、口径警告（如 `outstanding_wan`、`NO_TRADE`、`YTM`/`YTE`）。
3. `list_saved_workspaces(data_dir, query="")`：读取 `saved_workspaces.json` 并按关键词过滤。
4. `run_readonly_sql(db_path, sql, max_rows=200)`：
   - 正常执行 `SELECT` 与 `WITH ... SELECT`；
   - 拒绝 `INSERT` / `UPDATE` / `DELETE` / `DROP` / `ALTER` / `ATTACH` / `PRAGMA writable_schema=1` / 多语句 `;` 拼接；
   - 拒绝查询 `import_plans` 与 `import_plan_items`；
   - 超过 `max_rows`（上限 `1000`）时截断并置 `truncated=True`。
5. `export_query_to_xlsx(db_path, data_dir, sql, out_path=None, sheet_name="查询结果", chinese_headers=True)`：写入有效 `.xlsx` 到 `<data_dir>/exports/`（或指定 `.xlsx` 路径），非 `.xlsx` 后缀必须拒绝。
6. `list_skills()` 与 `get_skill(skill_id)`：解析 `backend/resources/skills/*.md` 全部 3 个 Skill，不存在的 `skill_id` 抛 `AgentToolError`。

- [ ] **Step 2: 运行测试确认失败**

Run: `.\.venv\Scripts\python.exe -m pytest tests/backend/test_agent_tools.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'backend.app.services.agent_tools'`)

- [ ] **Step 3: 实现 `backend/app/services/agent_tools.py`**

安全关键点：
- 使用 `sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True, timeout=5)` 打开只读连接，并执行 `PRAGMA query_only = ON`。
- 注册 `connection.set_authorizer(_readonly_authorizer)`：仅放行 `sqlite3.SQLITE_SELECT`、`sqlite3.SQLITE_READ`（且 `arg1 not in {"import_plans", "import_plan_items"}`）、`sqlite3.SQLITE_FUNCTION`，其余全部返回 `sqlite3.SQLITE_DENY`。
- 剥离首尾注释后检查语句仅允许以 `SELECT` 或 `WITH` 开头且禁止分号多语句。
- 注册 `connection.set_progress_handler` 实现 5000ms 超时中断。
- Skill 加载通过 `resolve_resource_path("skills")` 读取，同时兼容开发源码与 PyInstaller 打包目录。

- [ ] **Step 4: 运行测试确认通过**

Run: `.\.venv\Scripts\python.exe -m pytest tests/backend/test_agent_tools.py -v`
Expected: 全部 `PASSED`

- [ ] **Step 5: 提交 Task B2**

```bash
git add backend/app/services/agent_tools.py tests/backend/test_agent_tools.py
git commit -m "feat(mcp): implement read-only SQLite agent tool layer with authorizer guard"
```

---

### Task B3: 零外部依赖 stdio MCP Server `mcp_server.py`

**Files:**
- Create: `backend/app/mcp_server.py`
- Create: `tests/backend/test_mcp_server.py`

- [ ] **Step 1: 编写 `tests/backend/test_mcp_server.py` 失败单测**

覆盖：
1. 内存流会话测试：
   - `initialize` 返回 `protocolVersion: "2024-11-05"`、`capabilities`（`tools`、`resources`、`prompts`）以及包含 Skill 触发索引表与口径铁律的 `instructions`；
   - `tools/list` 返回全部 7 个工具（`list_tables`、`get_schema_dictionary`、`list_saved_workspaces`、`run_readonly_sql`、`export_query_to_xlsx`、`list_skills`、`get_skill`）；
   - `tools/call` 调用 `list_tables`、`run_readonly_sql`（含拦截 `DELETE` 返回 `isError: true`）、`get_skill`、`list_saved_workspaces`、`export_query_to_xlsx`；
   - `resources/list` 与 `resources/read`（读取 `bond-observatory://skills/bond_liquidity_review`）；
   - `prompts/list` 与 `prompts/get`。
2. 子进程端到端测试：通过 `subprocess.Popen([sys.executable, "-m", "backend.app.mcp_server"])` 配合 `BOND_OBS_DATA_DIR` 发送 `initialize` + `tools/list` 验证 stdout 纯净 JSON-RPC 行协议（无杂散日志污染 stdout）。

- [ ] **Step 2: 运行测试确认失败**

Run: `.\.venv\Scripts\python.exe -m pytest tests/backend/test_mcp_server.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'backend.app.mcp_server'`)

- [ ] **Step 3: 实现 `backend/app/mcp_server.py`**

- 仅用 Python 标准库 `sys` / `json` 读写行分隔 JSON-RPC 2.0（兼容常见 stdio MCP 客户端，包括 OpenCode）。
- `initialize` 的 `instructions` 自动由 `list_skills()` 生成紧凑的「Skill ID / 用途 / 触发条件」索引表 + 3 条口径铁律。
- 工具执行异常统一返回 MCP 规范的 `{"content": [{"type": "text", "text": ...}], "isError": True}`，不崩溃退出主循环。
- 所有诊断日志只写 `sys.stderr`，绝不写入 `sys.stdout`。

- [ ] **Step 4: 运行测试确认通过**

Run: `.\.venv\Scripts\python.exe -m pytest tests/backend/test_mcp_server.py -v`
Expected: 全部 `PASSED`

- [ ] **Step 5: 提交 Task B3**

```bash
git add backend/app/mcp_server.py tests/backend/test_mcp_server.py
git commit -m "feat(mcp): add zero-dependency stdio MCP server with tools, resources, and prompts"
```

---

### Task B4: Sidecar `mcp` 子命令、PyInstaller 打包配置与设置页一键复制

**Files:**
- Modify: `backend/sidecar_entry.py`
- Modify: `backend/bond_observatory_sidecar.spec`
- Modify: `backend/app/routers/system.py`
- Modify: `site/app/src/pages/SettingsPage.jsx`

- [ ] **Step 1: 更新 `backend/sidecar_entry.py` 支持 `mcp` 子命令**

在 `main()` 最顶部（校验 `BOND_OBS_PORT` / `BOND_OBS_TOKEN` 之前）：
```python
    if len(sys.argv) > 1 and sys.argv[1] == "mcp":
        from backend.app.mcp_server import main as mcp_main
        return mcp_main()
```

- [ ] **Step 2: 更新 `backend/bond_observatory_sidecar.spec`**
  - 将 `backend/resources/skills/*.md` 收纳进 `datas`（目标目录 `"resources/skills"`）；
  - 在 `hiddenimports` 补充：
    - `"backend.app.mcp_server"`
    - `"backend.app.services.agent_tools"`
    - `"backend.app.services.workspace_store"`
    - `"backend.app.routers.workspaces"`

- [ ] **Step 3: 扩展 `backend/app/routers/system.py` 与 `site/app/src/pages/SettingsPage.jsx`**
  - 在 `/api/settings/status` 新增 `mcp` 字段：
    - `command`: 若 `getattr(sys, "frozen", False)` 为 `sys.executable`，否则返回 `sys.executable` 与 `args: ["-m", "backend.app.mcp_server"]`；
    - `args`: frozen 时为 `["mcp"]`；
    - `opencodeSnippet`: 预拼好的 OpenCode MCP JSON 配置片段（含 `BOND_OBS_DATA_DIR` 提示说明）。
  - 在 `SettingsPage.jsx` 新增「**AI / MCP 只读接入（OpenCode 等）**」卡片：展示只读数据库路径、Sidecar 命令，并提供「**一键复制 OpenCode MCP 配置**」按钮及复制成功提示。

- [ ] **Step 4: 验证打包与全量构建**

Run: `.\.venv\Scripts\python.exe -m pytest tests/backend/test_mcp_server.py tests/backend/test_agent_tools.py tests/backend/test_workspaces.py -v`
Expected: 全部 `PASSED`
Run: `npm --prefix site/app run build:local`
Expected: 构建成功（exit 0）

- [ ] **Step 5: 提交 Task B4**

```bash
git add backend/sidecar_entry.py backend/bond_observatory_sidecar.spec backend/app/routers/system.py site/app/src/pages/SettingsPage.jsx
git commit -m "feat(mcp): wire sidecar mcp subcommand, spec datas, and settings copy card"
```

---

### Gate B：Phase B 独立子代理验收与最终验证

- [ ] **Step 1: 派发独立验收子代理对 Phase B 做全量核查**
  - 核查范围对照 [2026-12-19-sqlite-mcp-tools-design.md](file:///e:/LLMproject/Github/bond-observatory/docs/superpowers/specs/2026-12-19-sqlite-mcp-tools-design.md)：
    1. 7 个工具全部只读安全、`set_authorizer` 严格拒绝写操作与内部调度表；
    2. `initialize.instructions` 包含全部内置 Skill 触发索引，`list_skills` / `get_skill` / `resources` / `prompts` 协议一致；
    3. `sidecar_entry.py mcp` 与 `bond_observatory_sidecar.spec` 正确收录 `resources/skills` 与新模块；
    4. 设置页「AI / MCP 只读接入」一键复制配置准确可用。
- [ ] **Step 2: 全量回归测试**
  - `.\.venv\Scripts\python.exe -m pytest tests/backend/ -v`
  - `node --test site/app/src/content/shared/observatory/*.test.mjs`
  - `cargo test --manifest-path src-tauri/Cargo.toml`
  - `npm --prefix site/app run build:local`
- [ ] **Step 3: 条件性 Sidecar 重编与打包冒烟**
  - 检查是否有进程锁定 `src-tauri/binaries/bond-observatory-sidecar-*.exe`：若无锁定则执行 `npm run sidecar:build`，并向编译产物发送 `initialize` JSON-RPC 握手验证内置 Skill 与工具清单正常返回；若被正在运行的桌面端窗口占用，在汇报中明确标注。
