# Bond Observatory 看板自选方案保存与恢复设计规格书

- **日期**：2026-12-19
- **适用分支**：`feat/phase2-macos-round9`
- **状态**：待审阅（已通过 `/grill-me` 需求对齐）

---

## 一、背景与目标

当前「分析看板」由「公共配置 / 行情比较 / 筹码分布」三个跨页联动组成，研究一次组合通常需要勾选多只债券与基准曲线、设置观察期窗口、配置图例自定义分组、调整量能/插值参数，以及搭建多个筹码分组。由于状态分散在多个子页中，切换组合或重启应用后需要重新配置，难以快速复盘与团队共享。

本任务交付「看板自选方案保存与恢复」能力：
1. 在看板右上角提供统一的「保存快照」入口，支持按需勾选要保存的子页截面，并填写方案名称与注释；
2. 在左侧主导航新增独立「自选方案」管理页，集中查看、检索、置顶、编辑、复制、导入/导出 JSON，并一键恢复到分析看板；
3. 方案文件随自定义存储目录一同安全迁移，不影响现有 SQLite `SCHEMA_VERSION = 2` 与数据包导入导出契约。

---

## 二、交互入口与页面形态

### 1. 左侧主导航
在 `DesktopShell.jsx` 新增独立导航项「**自选方案**」（`workspaces`），导航顺序调整为：
`分析看板` → `自选方案` → `数据导入` → `数据集浏览器` → `设置`

### 2. 分析看板右上角入口
- 常驻「**保存快照**」主按钮；
- 若当前看板是从某个已保存方案加载而来，按钮左侧显示紧凑状态徽章：`当前方案：<方案名>`（若加载后用户改动了看板配置，显示未保存改动圆点提示）。

### 3. 「保存快照」弹窗（输入与交互）
- **保存模式**（仅当当前已加载某方案时显示）：单选 `覆盖更新当前方案` / `另存为新方案`（未加载方案时固定为新建）；
- **方案名称**：必填，1–80 字符（首尾去空格后非空）；
- **注释**：选填，多行文本（上限 1000 字符），用于记录保存目的、研究结论或关注重点；
- **包含子页**（按需勾选，默认全选）：
  - `公共配置`（基础必选、锁定勾选：含选券与基准曲线、勾选/隐藏状态、公共默认观察期）
  - `行情比较`（默认勾选，可取消）
  - `筹码分布`（默认勾选，可取消）
- **即将保存摘要**：实时展示所含债券数、基准曲线数、公共日期区间、图例分组数、筹码分组数。

### 4. 「自选方案」管理页（`WorkspacesPage.jsx`）
- **顶部工具栏**：搜索框（按方案名称、注释、包含的债券代码/简称实时过滤）+ 「**导入方案 JSON**」按钮（桌面端/Web 端均支持选择 `.json` 文件）；
- **排序规则**：置顶方案（`pinned === true`）排在前面，同级按 `updatedAt` 倒序排列；
- **方案卡片展示**：
  - 置顶标记 + 方案名称 + 包含子页徽章（`公共配置` / `行情比较` / `筹码分布`）
  - 保存时间（`updatedAt` 按本地时间格式化，悬停显示 `createdAt`）+ 注释正文
  - 摘要信息：券数 / 曲线数、公共日期区间、筹码分组数 / 图例分组数
- **卡片操作**：
  - 「**加载至看板**」（主按钮）：切回 `dashboard` 页面并恢复该方案；
  - 「**置顶 / 取消置顶**」；
  - 「**编辑**」（弹窗修改方案名称与注释，不改动截面快照）；
  - 「**复制**」（创建副本，名称默认追加 `（副本）`）；
  - 「**导出 JSON**」（桌面端通过现有 `adapter.saveExportFile` 弹出系统另存为对话框并提示路径 +「打开所在文件夹」，Web 端回退 `<a download>`）；
  - 「**删除**」（二次确认弹窗）。

---

## 三、快照数据模型与状态范围

### 1. 存储记录结构（`WorkspaceRecord`）
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "name": "横琴主体短久期对比",
  "note": "观察 23大横琴MTN002A 与 26华发集团SCP002 在 11-12 月成交放量与利差收敛",
  "pinned": true,
  "createdAt": "2026-12-19T01:55:00Z",
  "updatedAt": "2026-12-19T02:10:00Z",
  "sections": ["config", "market", "chips"],
  "landingRoute": "market",
  "summary": {
    "bondCount": 4,
    "curveCount": 1,
    "bondCodesPreview": ["102381742.IB", "012680492.IB"],
    "dateRange": { "start": "2026-09-17", "end": "2026-12-17" },
    "chipGroupCount": 2,
    "legendGroupCount": 2
  },
  "snapshot": {
    "config": {
      "ids": ["102381742.IB", "012680492.IB", "curve:1232@3.0Y"],
      "hidden": [],
      "start": "2026-09-17",
      "end": "2026-12-17"
    },
    "market": {
      "marketRange": null,
      "tenorBasis": "fixed",
      "tenorDate": "2026-09-17",
      "market": {
        "metric": "yield",
        "mode": "median",
        "period": "day",
        "showValues": true,
        "showTrades": true,
        "interpolate": true,
        "maxGap": 30,
        "family": "中债中短期票据收益率曲线"
      },
      "colorMode": "bond",
      "legendMode": "issuer",
      "legendDefinitions": [],
      "volumeOpen": true,
      "volume": {
        "metric": "face",
        "stacked": true,
        "faceUnit": "万元",
        "ma5": false,
        "ma10": false,
        "window": 20,
        "baselineMode": "strict"
      },
      "volumeOrder": { "bond": [], "issuer": [] },
      "periodApplied": null,
      "pricePinDate": null,
      "pin": null,
      "compare": {
        "open": true,
        "date": "2026-12-01",
        "a": "102381742.IB",
        "selected": ["012680492.IB"],
        "metric": "price",
        "left": "",
        "right": "",
        "advancedOpen": false
      }
    },
    "chips": {
      "mode": "groups",
      "selected": "102381742.IB",
      "width": "",
      "colorMode": "standard",
      "focusMode": "full",
      "singleWindow": null,
      "groups": [
        { "key": 1, "ids": ["102381742.IB"], "window": { "start": "2026-11-01", "end": "2026-12-17" } }
      ],
      "comparisonWindow": null
    }
  }
}
```

### 2. 各子页覆盖状态字段明细
- `snapshot.config`（必选）：`ids`、`hidden`（数组序列化）、`start`、`end`。
- `snapshot.market`（勾选 `market` 时保存，含 `ComparePanel` 同日比较）：
  - `marketRange`、`tenorBasis`、`tenorDate`、`market`（`metric`、`mode`、`period`、`showValues`、`showTrades`、`interpolate`、`maxGap`、`family`）
  - `colorMode`、`legendMode`、`legendDefinitions`
  - `volumeOpen`、`volume`（`metric`、`stacked`、`faceUnit`、`ma5`、`ma10`、`window`、`baselineMode`）、`volumeOrder`、`periodApplied`、`pricePinDate`、`pin`
  - `compare`（`open`、`date`、`a`、`selected`、`metric`、`left`、`right`、`advancedOpen`）
- `snapshot.chips`（勾选 `chips` 时保存）：
  - `mode`、`selected`、`width`、`colorMode`、`focusMode`、`singleWindow`、`groups`（`[{key, ids, window}]`）、`comparisonWindow`

### 3. 单方案 JSON 分享格式
```json
{
  "format": "bond_observatory_workspace",
  "version": 1,
  "exportedAt": "2026-12-19T02:10:00Z",
  "workspace": {
    "name": "横琴主体短久期对比",
    "note": "...",
    "sections": ["config", "market", "chips"],
    "landingRoute": "market",
    "summary": { "...": "..." },
    "snapshot": { "...": "..." }
  }
}
```
导入时由后端校验封装格式、版本号与必填字段，忽略外部携带的旧 `id` / 时间戳，重新分配本地唯一 `id` 与当前时间戳后写入清单。

---

## 四、跨子页采集、恢复与边界容错规则

### 1. 跨子页采集与恢复机制
- 利用 `DashboardContent.jsx` 同时挂载三个子页的特性，在 `DashboardContent` 维护快照采集注册表（`Observatory`（含 `ComparePanel`）与 `ChipsPanel` 注册只读状态 getter）及受控恢复通道（`restoreToken` + `restorePayload`）。
- 用户点击「保存快照」时，同步采集当前实时截面并弹出保存弹窗；修改名称/注释/勾选子页后提交持久化。

### 2. 部分子页恢复规则
- `config` 必选：严格还原保存时的 `start` / `end` 日期区间、`ids` 与 `hidden`；
- 包含 `market` 时还原行情全部状态；未包含时将行情比较重置为默认状态；
- 包含 `chips` 时还原筹码全部状态；未包含时将筹码分布重置为默认状态；
- 恢复后自动跳转到 `landingRoute`；若 `landingRoute` 不在 `sections` 内，则跳转至 `sections` 中优先级最高的子页（`market` > `chips` > `config`）。

### 3. 缺失债券容错规则
- 加载前将方案中的 `ids` 对照当前本地库目录校验（基准曲线对照 `meta.curveItems`）；
- 若部分债券已在本地库中被删除：自动从 `ids`、`hidden`、`legendDefinitions`、`compare`（`a`/`selected`/`left`/`right`）、`chips.selected` 与 `chips.groups[*].ids` 中级联剔除，正常加载其余有效债券，并在看板顶部弹出提示横幅：`方案「<名称>」已加载；其中 N 只债券在本地库中已不存在，已自动忽略（代码列表）`；
- 若方案内全部债券均已不存在：仍正常切回看板并展示提示横幅，不崩溃、不静默篡改原方案文件。

### 4. 严格日期还原
- 加载方案时严格保持保存的 `start` / `end` 与各组独立窗口，不自动延展到最新交易日。

---

## 五、持久化存储、目录迁移与后端 API

### 1. 存储选型（方案 A）
- 在当前生效的 `data_dir` 下独立存放 `saved_workspaces.json`（与 `observatory_v2.sqlite` 同级），不升级 SQLite `SCHEMA_VERSION = 2`，不污染金标库和数据包导出；
- 顶层结构：`{ "version": 1, "items": [ ... ] }`；
- 后端使用模块级线程锁 + 临时文件写入 + `os.replace` 原子替换；文件不存在时视为空列表；文件 JSON 损坏时明确报错，拒绝静默覆盖原文件。

### 2. 目录迁移联动
- 将 `"saved_workspaces.json"` 加入 `src-tauri/src/storage.rs` 的 `OPTIONAL_SYNC_FILES`，确保用户在设置页执行「更改存储目录 / 迁移」时自选方案自动随数据库与凭据一并迁移并完成 SHA-256 校验。

### 3. 后端 API（`backend/app/routers/workspaces.py` + `backend/app/services/workspace_store.py`）
- `GET /api/workspaces`：返回按 `pinned DESC, updatedAt DESC` 排序的方案列表；
- `POST /api/workspaces`：新建方案（服务端校验字段并生成 UUID 与 `createdAt`/`updatedAt`）；
- `PUT /api/workspaces/{workspace_id}`：更新方案（支持覆盖快照与摘要，或仅修改 `name`/`note`/`pinned`）；
- `DELETE /api/workspaces/{workspace_id}`：删除方案；
- `POST /api/workspaces/import`：校验单方案 JSON 封装与字段合法性（单文件大小上限 2 MiB），分配新 UUID 后入库。

---

## 六、前端模块划分与测试验收清单

### 1. 模块划分
- 纯函数模型：`site/app/src/content/shared/observatory/workspacePreset.js`（快照构建、部分子页恢复合并、缺失券级联清洗、搜索过滤、导出 JSON 封装与导入前校验）；
- 页面与弹窗：`site/app/src/pages/WorkspacesPage.jsx`、`site/app/src/components/SaveWorkspaceModal.jsx`；
- 接入改动：`DesktopShell.jsx`、`DashboardContent.jsx`、`Observatory.jsx`、`ComparePanel.jsx`、`ChipsPanel.jsx`、`localApiAdapter.js`。

### 2. 测试验收清单
- **后端单测**（`tests/backend/test_workspaces.py`）：
  - 空目录读取、新建、覆盖更新、仅改名称/注释/置顶、置顶排序、删除；
  - 原子写入与损坏 JSON 文件拒绝静默覆盖；
  - 单方案 JSON 导入合法用例与非法拦截（错误 `format`、空名称、超长注释、缺失 `config`、超大载荷）。
- **前端纯函数单测**（`site/app/src/content/shared/observatory/workspacePreset.test.mjs`）：
  - 全量与部分子页快照采集；
  - 部分子页恢复时未含子页正确重置为默认状态；
  - 缺失券级联清洗（含筹码多分组、自定义图例、同日比较）与全部缺失兜底；
  - 关键词搜索（名称 / 注释 / 债券代码与简称）。
- **Rust 迁移回归**：`cargo test --manifest-path src-tauri/Cargo.toml` 确认 `saved_workspaces.json` 纳入 `OPTIONAL_SYNC_FILES` 后迁移链路正常。
