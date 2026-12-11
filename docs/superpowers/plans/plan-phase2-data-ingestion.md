# Bond Observatory 阶段二实施计划（70% 准施工级 + 30% 前端弹性接缝 · 本机 DM + Wind 采集与补数闭环）

- **计划文件**：`docs/superpowers/plans/plan-phase2-data-ingestion.md`
- **文档定位**：**70% 准施工级（后端采集管道、既有内核复用边界、SQLite 契约、状态机与 API 路由已锁死）+ 30% 弹性接缝（前端组件排布与状态胶水按阶段一真实产物 5 分钟重基线）+ Re-baseline 闸门 + 交接修订清单**。
- **对应阶段**：阶段二（本机 DM + Wind 采集与补数闭环：接通真实外部数据源，无缝写入阶段一 9+3 SQLite 底座）
- **上游基准**：
  - 定稿设计说明书：`docs/superpowers/specs/2026-12-06-local-cloud-architecture-design.md`（v2.3）
  - 阶段一实施计划：`docs/superpowers/plans/plan-phase1-local-core.md`（Task 1.1 Schema v2、Task 1.3 FastAPI 安全与路由规范、Task 1.5/1.7 前端槽位）
  - 交互线稿定稿版：`docs/superpowers/specs/2026-12-06-ui-wireframe-v3.html`
- **覆盖大目标**：`G3`（`R3.1` ~ `R3.4`），联动 `G2(R2.3)`（双口径提示与 `NO_TRADE` 不误报）及 `G5(R5.1)`（中债官网基准曲线直拉次级同步入口，完全不依赖 Wind）。
- **准入门槛**：阶段一全部 4 项收官验收标志必须全部通过（`verify_phase1_acceptance.py` 退出码 `0`），方可启动阶段二编码。

---

## 0. 开工前复核闸门（Re-baseline Gate）

> **核心原则**：本计划中**后端采集内核（统一归口 `backend/app/` 并封装复用 `workflow/` 既有成熟实现）、9+3 表写入契约、三态分流、单活锁状态机与 API 契约（约 70%）已锁死**，可直接按 TDD 细纲开工；开工前仅需 **5 分钟** 核对阶段一真实代码产物，对 **30% 前端接缝与打包细节** 完成轻量重基线（Re-baseline）即可进入编码。

| 复核维度 | 占比归属 | 5 分钟核对清单（对照阶段一真实产物） | 重基线动作 | 阻断条件（不满足禁止开工） |
| :--- | :---: | :--- | :--- | :--- |
| **1. SQLite 9+3 Schema 与枚举** | 70% 已锁死 | 核对 `backend/app/db/schema.sql`（`PRAGMA user_version = 2`）：9 张业务表精确表名/列名、`wind_interbank_daily.fetch_status IN ('OK','NO_TRADE')`、`historical_outstanding.is_approx IN (0,1)`、`import_plans.status IN ('DRAFT','RUNNING','PAUSED_CAPTCHA','PAUSED_USER','COMPLETED','ABANDONED')`、`channel_mode IN ('DM_WIND','DM_ONLY')`、`idx_import_plans_single_active` 唯一索引。 | 若阶段一真实 DDL 与 Plan 1 Task 1.1 完全一致，**零迁移直接复用**；若有字段微调，仅更新 `Task 2.1/2.4` 的列名映射或追加幂等 Migration。 | 9 张业务表发生混表、缺失 `fetch_status` / `is_approx` 约束或缺失单活唯一索引。 |
| **2. FastAPI 入口与安全中间件** | 70% 已锁死 | 核对应用工厂入口（Plan 1 为 `backend/app/main.py::create_app`，若阶段一保留了 `backend/server.py` 包装层需同步确认）、统一目录 `backend/app/`、统一前缀 `/api/*`、`backend/app/security.py::LocalSecurityMiddleware`（`X-Local-Token` + `ALLOWED_ORIGINS_REGEX`）、WAL 并发写锁与错误响应格式。 | 将 `Task 2.5` 的 `/api/import/*` 与 `/api/settings/dm\|wind` 路由直接挂载至真实入口，复用现成安全中间件；确认长任务在后台线程/协程运行不阻塞 `/api/observatory/*`。 | 未开启 WAL 模式，或路由未受 `X-Local-Token` + `Origin` 中间件保护。 |
| **3. 前端槽位、状态管理与组件库** | **30% 弹性接缝** | 核对 `site/app/src/shell/DesktopShell.jsx` 中 `ImportPlaceholderPage.jsx` 与 `SettingsPage.jsx` 挂载方式、`localApiAdapter.js` 请求封装、阶段一实际使用的状态管理与 Toast/Drawer/Modal/Table 组件、以及 `tokens.css` 双皮肤 CSS 变量清单。 | 将 `Task 2.6` 的 4 步导入向导、单活横幅、Wind 补数抽屉、DM 账号密码与风控兜底卡、以及公共基础设施双按钮分层卡对齐到真实槽位与组件库；明确进度通道选 SSE 还是轮询。 | 新建 UI 脱离 `claude-paper` / `codex-crisp` CSS 变量体系或引入第三方外框依赖。 |
| **4. Tauri v2 与 Sidecar 打包配置** | **30% 弹性接缝** | 核对 `backend/bond_observatory_sidecar.spec`、`src-tauri/tauri.conf.json`、`backend/app/paths.py::get_data_dir()` 及 macOS `Info.plist` 注入机制。 | 在打包清单中按 OS 条件纳入 `pywin32`（Windows，DPAPI 走系统 Win32 API，**不引入 `keyring`**）、轻量 WebSocket/HTTP 依赖以及被复用的 `workflow/` 采集子模块；在 macOS `Info.plist` 注入 `NSAppleEventsUsageDescription`。 | 关窗后 Sidecar 残留锁库，或无法在 macOS 包内注入 `NSAppleEventsUsageDescription`。 |

**签出动作**：在当期 PR 描述或 `docs/superpowers/plans/` 追踪备注中记录 `阶段一 Commit SHA`、`Schema 版本`、`FastAPI 入口路径`、`进度推送方式（SSE/轮询）` 4 项核对结果，即刻进入 Wave 1 开发。

---

## 1. HTML 线稿参考置信度边界（T1 / T2 / T3 / T4）

本阶段对应交互线稿 `2026-12-06-ui-wireframe-v3.html` 中的 **数据导入页（`#page-import`，含 4 步向导、单活任务横幅 `#resume-banner`、Wind 补数抽屉 `#wind-template-drawer`）**、**设置页 DM 账号密码、Wind 驱动状态与公共基础设施同步卡（`#page-settings`）** 以及 **左侧栏状态指示区**。

| 置信度等级 | 工程约束定义 | 本阶段具体落点（对照线稿） |
| :--- | :--- | :--- |
| **T1 · 强约束**（对应线稿 `L1`） | **红线级 UI/交互契约**，必须 100% 满足，不得删减或弱化。 | 1. **双皮肤一致性**：向导步骤条、互斥单选卡片、状态点、进度日志框、补数抽屉全部严格复用 `claude-paper` 与 `codex-crisp` CSS 变量及 `tabular-nums` 等宽数字。<br>2. **单活任务锁横幅（`#resume-banner`）**：只要存在未完成方案，顶部横幅必须常驻可见（并在左侧栏“数据导入”入口呈现状态指示点），明确提供“过验证/继续续传”与“放弃方案”操作；未释放锁前严禁新建方案。<br>3. **Step 2 互斥通道单选 + 补 Wind 缺口独立开关**：完整模式（`DM_WIND`）与极速降级模式（`DM_ONLY`）互斥单选；独立复选框 `backfill_wind_gaps` 控制“同时补齐所选区间内已有日期的 Wind 缺口”。<br>4. **Step 3 执行前汇总预估页**：正式开跑前必经此确认步，必须展示待拉取券数分类（`FULL` / `INCREMENTAL` / `WIND_GAP_ONLY` / `SKIP`）、预估增量体量、预估总耗时、超大批次风险预警，以及逐券移出并实时重算能力。<br>5. **设置页 DM 账号密码仅存本机受限加密文件 + Wind 双端驱动状态可见 + 公共基础设施双按钮分层**（零管理员解锁元素）。 |
| **T2 · 弹性布局**（对应线稿 `L2`） | **信息维度与操作能力必须齐全**，具体排布、列宽、抽屉/弹窗形态、筛选条密度可按阶段一实际组件库微调。 | 1. **Step 1 双入口选券与筛选条**：按发行人实时搜索 vs 批量粘贴代码/简称切换；重名/未识别人工确认条；按成交量/成交天数/剩余期限排序、节点日期与存续状态筛选、本地覆盖区间列。<br>2. **Step 4 持久化执行面板**：总进度条、当前券与 Wind 批次进度、实时滚动日志区、“暂停并保留断点”与“仅重试失败项”按钮。<br>3. **Wind 缺口模板补数抽屉（`#wind-template-drawer`）**：下载标准模板（`.xlsx`/`.csv`）、上传预检、分表展示校验通过行数与拦截原因（抽屉或对话框皆可）。 |
| **T3 · 占位示意**（对应线稿 `L3`） | **仅作视觉示意的模拟数据**，绝不可硬编码，也不作为验收标准。 | 线稿演示数字与文案：`import_plans#20261211-01`、`32/50`、`~4,820 行`、`约增 1.2 MB`、`~2 分 40 秒`、示例券 `24建集Y1` / `23建发MTN005` / `23某债07` / `999999.IB`、侧栏 `1,141 券`、固定假日志文本。 |
| **T4 · 严禁照搬的演示产物** | **线稿 HTML 专用的原型脚手架**，生产代码中必须彻底剔除。 | 1. 顶部深色模式切换条 `.sim-bar` 及其内联按钮。<br>2. 验收等级图例 `.tier-legend`、`.tier` 徽章与 `#tier-toggle` 开关。<br>3. 原生 `alert()` 弹窗——必须替换为阶段一统一的 Toast / Banner / 异步反馈组件。<br>4. 线稿 `<script>` 中无状态校验的 `onclick="setStep(4)"` / `classList.add('hidden')` 伪跳转——必须由后端单活锁与向导状态机严格驱动。 |

---

## 2. 冻结红线（Frozen Invariants）

以下 7 条为阶段二架构级硬边界，**任何重构、并行施工或性能优化均不得违背**：

1. **统一 `backend/app/` 目录、复用仓库成熟采集内核、OpenBB `Provider + TET` 与 9 表绝对分离**
   - 全部新建后端模块统一归口至 `backend/app/`（`backend/app/providers/*`、`backend/app/services/*`、`backend/app/routers/*`），与阶段一完全一致。
   - **禁止重复造轮子**：所有外部数据源（`DMProvider`、`WindProvider`、`ChinaBondProvider`）必须优先封装或增量改造仓库既有成熟采集内核（`workflow/curve_chinabond.py`、`workflow/vendor/dm_history_mcp/*`、`workflow/dm_source.py`、`workflow/vendor/wind_excel_fetch/excel.py`、`workflow/wind_source.py`、`workflow/exercise_balance.py`、`workflow/normalize.py`），统一继承 `BaseProvider` 并通过 `ProviderRegistry` 管理，强制执行 **TET（`transform_query` → `extract_raw` → `transform_data`）** 三段式：
     - `transform_query`：标准化债券代码（`.IB`/`.SH`/`.SZ`/`.BJ`）、结合 `market_calendar` 与存续期裁剪日期区间、调用三态缺口计算器切片；
     - `extract_raw`：仅执行外部通道读取，返回原始未清洗载荷，**严禁直写 SQLite**，去除旧脚本中间文件落盘耦合改为内存流式产出；
     - `transform_data`：完成字段映射、调用 Plan 1 `backend/app/db/dedup.py::assign_dedup_hashes` 做同秒多笔去重、交易所逐笔日聚合、显式执行 Wind 单位换算（如 `b_dq_amount` 元→万元 ÷ `10000`）、`fetch_status` 三态与 `is_approx` 标记，输出标准 `NormalizedBatch` 交由 Repository 事务落库。
   - **绝不混表**：`bonds`、`dm_trades`、`dm_valuations`、`wind_interbank_daily`、`dm_exchange_daily`、`historical_outstanding`、`market_calendar`、`curve_registry`、`benchmark_curves` 各归其表。

2. **DM 原生无感登录（无头 Chrome + 原生 CDP）+ 本机受限加密凭证存储 + 独立 `--user-data-dir` + 风控弹窗接管**
   - **严禁引入 Playwright / Puppeteer / Selenium**，**严禁引入 `keyring`**。
   - **本机受限加密凭证存储**：设置页保留 DM 账号密码表单；DM 账号密码与登录会话统一存放在 `backend/app/paths.py::get_data_dir()` 下的系统受限加密文件中（macOS/Linux 强制 `0600` 权限，Windows 使用系统原生 DPAPI `CryptProtectData`/`CryptUnprotectData` 加密），绝不落明文日志、绝不上传云端。
   - **常规拉数纯 HTTP + 复用签名协议**：业务数据拉取走纯 HTTP 会话复用，必须直接复用 `workflow/vendor/dm_history_mcp/signing.py` 与 `client.py` 中的 `device_id` / `v` / `qIntl` MD5 请求签名。
   - **默认无头无感登录，按需切可见窗口**：首次登录、测试连接或会话过期时，后台默认以**无头 Chrome（`--headless=new`）+ 轻量原生 WebSocket CDP** 复用 `browser_bootstrap.py`（独立 `--user-data-dir=<get_data_dir()>/dm-chrome-profile`、`--remote-debugging-port=<free_port>` 与 `--host-resolver-rules`），自动填写 `#inputUsername` / `#inputPassword`、勾选 `#approve-privacy` 并点击登录截取会话，**日常全程不弹浏览器窗口**且绝不污染用户日常浏览器 Profile。
   - **风控/验证码自动切换人工接管**：仅在无头登录遇到验证码、风控或超时时，才自动切换为**可见独立 Chrome 窗口**（复用同一 `--user-data-dir`）交由人工验证；拉取中途检测到 `401/403`、登录失效或验证码/风控挑战时，先尝试一次无头静默刷新，仍需人工验证则立即抛出 `DMAuthRequiredError`，将 `import_plans.status` 置为 **`PAUSED_CAPTCHA`**，保留已落库券与当前券精确断点，弹出可见独立浏览器供人工过验证后一键续跑。

3. **Wind 跨平台硬规格（增量改造 Win COM `DispatchEx` + 新增 macOS AppleScript 实机口径）**
   - **Windows COM（`backend/app/providers/wind_win.py`）**：基于 `workflow/vendor/wind_excel_fetch/excel.py` 与 `workflow/wind_source.py` 增量改造——工作线程入口强制 `pythoncom.CoInitialize()`，`finally` 块强制 `pythoncom.CoUninitialize()`；将 `Dispatch('Excel.Application')` 改为 `win32com.client.DispatchEx("Excel.Application")` 启动**独立隔离实例**（严禁 `GetActiveObject` 劫持用户办公 Excel），设置 `Visible = False`、`DisplayAlerts = False`，退出前强释放 COM 对象并兜底终止自建子进程 PID，杜绝僵尸 `EXCEL.EXE`；**完整保留 `WDF.Addin` 加载项校验、`verify_control` 正对照校验、3 秒稳态等待、错误码分类与 `b_dq_amount` 元→万元（÷ 10000）换算**。
   - **macOS AppleScript（`backend/app/providers/wind_mac.py`）**：Tauri `Info.plist` 必须声明 `NSAppleEventsUsageDescription`；通过原生 `osascript` 驱动 Excel for Mac 与本地 `WindAddin` dylib，统一使用经实机验证零误差的 **`b_*` 直调公式**，严格按 **20 行/批** 写入并轮询采样，**结果连续稳定 3 秒**（无 `#N/A` / `Retrieving` / 数值跳变）后才读取落盘；同样遵循 `b_dq_amount` 元→万元（÷ 10000）换算，行权余额与口径归一化复用 `workflow/exercise_balance.py` 与 `workflow/normalize.py`。

4. **Wind `OK` / `NO_TRADE` / 未查 三态分流红线**
   - `wind_interbank_daily` 严格遵守 Plan 1 CHECK 约束：`fetch_status = 'OK'`（有效数值）、`fetch_status = 'NO_TRADE'`（已查确认无成交，**`avg_clean_price` / `face_volume_wan` / `amount_wan` 三列必须全为 `NULL`**，严禁写 `0` 或字符串）、**未查**（表中无该 `(bond_code, trade_date)` 行）。
   - `historical_outstanding` 严格遵守 Plan 1 Schema：`is_approx = 1`（`source_label='DM发行规模近似'`）、`is_approx = 0`（Wind 精确存量）、**未查**（表中无该日行）。
   - 缺口扫描、事后补缺、看板 `coverageAlerts` 全部统一按此三态分流。

5. **互斥通道单选 + 无 Wind 优雅降级 + 事后补 Wind 缺口**
   - Step 2 通道严格互斥二选一：`DM_WIND`（完整模式）vs `DM_ONLY`（极速降级模式）。本机无 Wind 或选 `DM_ONLY` 时平滑完结不报错，存量用 DM 发行规模近似写入 `historical_outstanding`（`is_approx=1`, `source_label='DM发行规模近似'`），且中债基准曲线仍可通过公开 HTTP 直拉独立更新。
   - 独立开关 `backfill_wind_gaps`（`0/1`）：开启后仅扫描选中区间内 `wind_interbank_daily` **未查** 的交易日及 `historical_outstanding` **未查或 `is_approx=1`** 的交易日；凡 `wind_interbank_daily` 已存在 `OK` 或 `NO_TRADE` 的日期 **100% 跳过**；拉到 Wind 精确存量后 `UPSERT` 升级覆盖原近似行（`is_approx=0`, `source_label='Wind Excel'`）。

6. **单活任务锁与逐券原子提交**
   - 严格复用 Plan 1 `import_plans` 唯一部分索引 `idx_import_plans_single_active ON import_plans(1) WHERE status IN ('RUNNING','PAUSED_CAPTCHA','PAUSED_USER')`：全库同一时刻最多允许 **1 个**未终态方案。
   - 存在活跃方案时，任何新建方案请求由后端返回 `409 Conflict` 且前端禁用新建；若批次结束时存在失败券（`failed_bonds > 0`），方案保持在 `PAUSED_USER` 持锁态，提示“仅重试失败项”或“放弃方案（转 `ABANDONED` 释放锁）”；全部完成才转 `COMPLETED` 释放锁。
   - **逐券原子提交**：每跑完 1 只券在单个 SQLite 事务内写入业务表并更新 `import_plan_items.status = 'DONE'` 与 `checkpoint_json`、递增 `import_plans.completed_bonds`。

7. **Wind 缺口标准模板补数遇本地无券 100% 拦截**
   - 标准模板（`.xlsx` / `.csv`）仅限补齐 `wind_interbank_daily` 与 `historical_outstanding`。
   - 预检阶段必须校验全部 `bond_code` 是否存在于本地 `bonds` 表：**只要有任意 1 只未收录，强制 `can_commit = False` 并 100% 拦截入库**，返回完整 `blocked_unknown_bonds` 清单，严禁写入孤儿行或捏造主表记录。

---

## 3. 任务依赖 DAG 与逐任务细纲（Task 2.1 ～ Task 2.6）

### 3.1 准确依赖 DAG 与并行波次

| 任务编号 | 任务名称 | 定位 | 前置依赖 | 并行波次 | 对应 Spec 目标 |
| :---: | :--- | :---: | :---: | :---: | :--- |
| **Task 2.1** | OpenBB `Provider + TET` 抽象基类（`backend/app/providers/`）+ 三态缺口计算器 + 封装复用 `workflow/curve_chinabond.py` 中债曲线 Provider | **准施工级** | 无（对齐 Plan 1 Task 1.1） | **Wave 1** | `G3(R3.1/R3.2)`, `G2(R2.3)`, `G5(R5.1)` |
| **Task 2.2** | DM 采集器（复用 `signing.py`/`client.py`/`browser_bootstrap.py`/`collector.py`/`valuation.py`/`dm_source.py`）+ 本机受限加密凭证 + 无头原生 CDP 无感登录与风控弹窗接管 | **准施工级** | `2.1` | **Wave 2**（可与 `2.3` 并行） | `G3(R3.1/R3.3)` |
| **Task 2.3** | Wind 跨平台适配器（增量改造 `wind_excel_fetch/excel.py` Win COM `DispatchEx` + 新增 Mac AppleScript `b_*` 20行/批 + `b_dq_amount` 元→万元换算）+ 复用行权余额与归一化 | **准施工级** | `2.1` | **Wave 2**（可与 `2.2` 并行） | `G3(R3.2)`, `G2(R2.3)` |
| **Task 2.4** | 单活持久化导入引擎、断点续传状态机、执行前预估器 + Wind 模板校验导入器 | **准施工级** | `2.1`, `2.2`, `2.3` | **Wave 3** | `G3(R3.1/R3.2/R3.3/R3.4)` |
| **Task 2.5** | FastAPI `/api/import/*` 与 `/api/settings/dm\|wind` 路由挂载（含 `POST /api/settings/dm/credentials` 与公共曲线次级同步接口） | **准施工级** | `2.4` | **Wave 4** | `G3(R3.1~R3.4)`, `G5(R5.1/R5.2)` |
| **Task 2.6** | 前端 4 步导入向导、重名人工确认、单活横幅、Wind 补数抽屉、DM 账号密码与风控兜底卡、以及公共基础设施双按钮分层 | **弹性接缝** | `2.5`（UI 骨架可提前用 mock 并行） | **Wave 5** | `G3(R3.1~R3.4)`, `G1(R1.2)`, `G5(R5.1)` |

> **并行路径**：`2.1` 完工后，`2.2`（DM）与 `2.3`（Wind）在独立 worktree 完全并行；`2.6` 的 UI 组件骨架可在 `2.5` 契约锁定后同步开发，待 `2.5` 就绪联调收官。

---

### Task 2.1 · OpenBB `Provider + TET` 抽象基类 + 三态缺口计算器 + 中债官网曲线 Provider

- **任务定位**：`准施工级` ｜ **前置依赖**：无（直接依赖 Plan 1 Task 1.1 Schema v2）
- **对应 Spec**：`G3(R3.1/R3.2)`、`G2(R2.3)`、`G5(R5.1)`

#### 1. 精确文件与核心类/函数签名
- `backend/app/providers/__init__.py` & `backend/app/providers/base.py`
  - `class ProviderHealth(BaseModel)`：`available: bool`, `driver: Literal["http","cdp","win_com","mac_applescript","none"]`, `detail: str`, `checked_at: str`
  - `class NormalizedBatch(BaseModel)`：按 9 表分槽承载标准化记录（`bonds`, `dm_valuations`, `dm_trades`, `dm_exchange_daily`, `wind_interbank_daily`, `historical_outstanding`, `curve_registry`, `benchmark_curves`），内置禁止 `NaN`/`Infinity` 校验。
  - `class BaseProvider(ABC)`：
    - `name: ClassVar[str]`
    - `check_health(self) -> ProviderHealth`
    - `transform_query(self, params: dict) -> dict`
    - `extract_raw(self, query: dict) -> Any`
    - `transform_data(self, raw: Any, query: dict) -> NormalizedBatch`
    - `fetch(self, params: dict) -> NormalizedBatch`（模板方法：严格按 `transform_query → extract_raw → transform_data` 执行）
  - `class ProviderRegistry`：`register(provider)`, `get(name)`, `health_report() -> dict[str, ProviderHealth]`
- `backend/app/providers/gap_planner.py`（精确对齐 Plan 1 `dm_valuations`、`wind_interbank_daily`、`historical_outstanding`、`market_calendar`）
  - `class BondGapPlan(BaseModel)`：`bond_code`, `market`, `action_type: Literal["FULL","INCREMENTAL","WIND_GAP_ONLY","SKIP"]`, `dm_missing_dates: list[str]`, `wind_ib_missing_dates: list[str]`, `wind_out_missing_dates: list[str]`, `skipped_ok_or_notrade_days: int`, `target_start: str | None`, `target_end: str | None`
  - `compute_bond_gap(conn: sqlite3.Connection, bond_meta: dict, date_start: str, date_end: str, channel_mode: Literal["DM_WIND","DM_ONLY"], backfill_wind_gaps: bool) -> BondGapPlan`：
    - 裁剪区间：`[max(date_start, issue_date), min(date_end, maturity_date or date_end)]`，结合 `market_calendar(market, is_open=1)` 得到有效交易日集合 `T`；
    - DM 缺口：`T - {trade_date in dm_valuations}`（空集且 `bonds` 已有则 DM 跳过）；
    - Wind 银行间缺口（仅 `market == 'IB'` 且 `channel_mode == 'DM_WIND'`）：扫描 `wind_interbank_daily` 中已有 `fetch_status IN ('OK','NO_TRADE')` 的日期集合 `W_done`，缺口为 `T - W_done`（若 `backfill_wind_gaps=False` 则仅取 `dm_missing_dates` 交集；若 `True` 则取全区间 `T - W_done`）；
    - Wind 存量缺口（`channel_mode == 'DM_WIND'`）：扫描 `historical_outstanding` 中 `is_approx = 0` 的日期集合 `O_exact`，缺口为 `T - O_exact`（含未查日与 `is_approx = 1` 近似日）。
- `backend/app/providers/chinabond_provider.py`
  - `class ChinaBondProvider(BaseProvider)`：**明确封装复用仓库既有 `workflow/curve_chinabond.py`**（直接复用其 `queryTree` / `searchYc` 官网接口调用、31 天区间自动分段、退避重试逻辑与 `check_control` 正对照校验），**严禁从零重写**；
  - 强调中债曲线为**纯公开 HTTP 直拉、完全不依赖 Wind**（无 Wind 的纯 DM 环境同样可独立调用）；
  - `transform_data(raw, query) -> NormalizedBatch`：将 `workflow/curve_chinabond.py` 返回的曲线元数据与收益率点位标准化映射至 `curve_registry` 与 `benchmark_curves`（`curve_id`, `trade_date`, `tenor_years`, `yield_pct`）。

#### 2. 简明 TDD 核心用例清单（Red → Verify）
- **测试文件**：`tests/backend/test_providers_base_and_gap.py`
  1. `test_tet_pipeline_executes_in_strict_order()`：验证 `fetch()` 严格按 `transform_query → extract_raw → transform_data` 顺序执行，且拒绝 `NaN`/`Infinity` 载荷。
  2. `test_gap_planner_skips_wind_ok_and_no_trade_dates(golden_db)`：对黄金样本 `232680045.IB`（含 `NO_TRADE`）与 `232480007.IB`（缺 >=15 日）调用 `compute_bond_gap`，断言 `NO_TRADE` 与 `OK` 日期 100% 计入 `skipped_ok_or_notrade_days` 且不出现在 `wind_ib_missing_dates`。
  3. `test_gap_planner_detects_is_approx_for_wind_backfill(golden_db)`：对 `240531.SH`（`is_approx=1`）在 `channel_mode='DM_WIND', backfill_wind_gaps=True` 下返回 `action_type='WIND_GAP_ONLY'` 且全部近似日期进入 `wind_out_missing_dates`。
  4. `test_gap_planner_dm_only_never_requests_wind(golden_db)`：`channel_mode='DM_ONLY'` 时 `wind_ib_missing_dates` 与 `wind_out_missing_dates` 必为空。
  5. `test_chinabond_provider_wraps_workflow_kernel_without_wind(monkeypatch)`：mock `workflow/curve_chinabond.py` 的 HTTP 底层，验证 65 天区间按 31 天分段调用 `queryTree`/`searchYc` 并执行 `check_control` 正对照校验，且在无 Wind 驱动环境下正常产出幂等 `curve_registry` + `benchmark_curves` 批次。
- **Verify 命令**：
  ```bash
  pytest tests/backend/test_providers_base_and_gap.py -v
  ```

#### 3. 定性 + 定量验收标准表

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 全部新模块归口 `backend/app/providers/`，建立统一 OpenBB 风格 `Provider + TET` 扩展底座，采集与落库彻底解耦；三态缺口引擎与 Plan 1 Schema v2 零偏差；中债官网曲线完整复用 `workflow/curve_chinabond.py` 成熟内核且完全不依赖 Wind。 | 1. `pytest tests/backend/test_providers_base_and_gap.py` 通过率 = `100%`；<br>2. `232680045.IB` 的 `OK`/`NO_TRADE` 日期重复拉取数 = `0`；<br>3. `240531.SH` 开启 `backfill_wind_gaps=True` 时 `is_approx=1` 日期检出率 = `100%`；<br>4. `ChinaBondProvider` 65 天区间分段数 `== 3`（31 天/段）、`check_control` 覆盖率 = `100%`、Wind 依赖调用数 = `0`。 |

---

### Task 2.2 · DM 采集器（复用既有内核）+ 本机受限加密凭证 + 无头原生 CDP 无感登录与风控弹窗接管

- **任务定位**：`准施工级` ｜ **前置依赖**：`Task 2.1`
- **对应 Spec**：`G3(R3.1/R3.3)`

#### 1. 精确文件与核心类/函数签名
- **既有仓库内核复用清单（严禁重写）**：
  - 直接复用 `workflow/vendor/dm_history_mcp/signing.py` 与 `client.py`（**必须完整保留 DM REST API 依赖的 `device_id` / `v` / `qIntl` MD5 请求签名协议**）；
  - 直接复用 `workflow/vendor/dm_history_mcp/browser_bootstrap.py`（独立 `--user-data-dir`、`--remote-debugging-port` 与 `--host-resolver-rules` 启动参数构造与进程生命周期管理）；
  - 直接复用 `workflow/vendor/dm_history_mcp/collector.py`、`valuation.py` 与 `workflow/dm_source.py` 的请求编排、字段解析与估值处理逻辑；
  - **定点改造范围**：仅将原 `session.py` 中的 `playwright` 替换为轻量原生 WebSocket CDP，并去除旧脚本中间文件落盘耦合改为内存流式产出 `NormalizedBatch`。
- `backend/app/providers/dm_credentials.py`（本机受限加密凭证存储，**严禁引入 `keyring`**）
  - 全部凭证与会话文件统一落在 `backend/app/paths.py::get_data_dir()` 下（如 `dm_credentials.enc`、`dm_session.enc`）：
    - **macOS / Linux**：应用数据目录内以受限权限 `0600`（`os.chmod(..., 0o600)`）保存本地加密凭证与会话；
    - **Windows**：调用系统原生 DPAPI（`ctypes.windll.crypt32.CryptProtectData` / `CryptUnprotectData`）加密落盘，绑定当前本机 Windows 登录用户上下文；
  - `save_dm_credentials(username: str, password: str) -> None` / `load_dm_credentials() -> tuple[str, str] | None` / `clear_dm_credentials() -> None`
  - `save_dm_session(cookies: dict, headers: dict, updated_at: str) -> None` / `load_dm_session() -> dict | None` / `clear_dm_session() -> None`
  - `get_dm_credential_summary() -> dict`（仅返回脱敏用户名、是否已配置密码、最近会话时间与独立 Profile 路径，**永不返回明文密码**）。
- `backend/app/providers/dm_cdp.py`（无头原生 CDP 自动填表 + 遇风控切换可见独立窗口）
  - `class DMAuthRequiredError(RuntimeError)`：携带 `reason: Literal["HTTP_401","HTTP_403","CAPTCHA_CHALLENGE","HEADLESS_TIMEOUT","SESSION_EXPIRED"]`, `url: str | None`。
  - `detect_chromium_executable() -> Path | None`：跨平台探测 Windows（Chrome/Edge 注册表与默认安装路径）与 macOS（`/Applications/Google Chrome.app/...`、Microsoft Edge）。
  - `get_dm_profile_dir() -> Path`：固定返回 `get_data_dir() / "dm-chrome-profile"`（绝不触碰用户日常浏览器目录）。
  - `class DMCDPSessionManager`：
    - `login_headless(username: str, password: str, login_url: str, timeout_sec: int = 45) -> dict`：复用 `browser_bootstrap.py` 以 **`--headless=new`** + `--user-data-dir=<dm_profile_dir>` + 随机空闲 `--remote-debugging-port` + `--host-resolver-rules` 拉起无头 Chrome，通过轻量原生 WebSocket CDP（`Page.navigate` / `Runtime.evaluate` / `Network.getAllCookies`）自动填写 `#inputUsername` 与 `#inputPassword`、勾选 `#approve-privacy` 并点击登录截取有效会话（日常全程不弹窗口）；若检测到验证码/滑块/风控 DOM 或超时，抛出 `DMAuthRequiredError(reason="CAPTCHA_CHALLENGE" | "HEADLESS_TIMEOUT")`；
    - `launch_auth_browser(login_url: str, timeout_sec: int = 300) -> dict`：仅在无头登录遇到验证码、风控或超时时调用，以**可见独立 Chrome 窗口**（复用同一 `--user-data-dir` 与 `--host-resolver-rules`）交由人工过验证，通过原生 CDP `Network.getAllCookies` 监听登录完成并保存会话后收口；
    - `ensure_valid_session(allow_visible_fallback: bool = False) -> dict`：优先复用本地有效会话；过期时自动用本机加密凭证执行 `login_headless` 静默刷新；仅当触发验证码/风控/超时时向上抛出 `DMAuthRequiredError`（或在 `allow_visible_fallback=True` 时切换可见独立窗口）。
- `backend/app/providers/dm_provider.py`
  - `class DMProvider(BaseProvider)`：
    - `search_issuers(keyword: str, limit: int = 20) -> list[dict]`（实时主体联想，含存续信用债数量）
    - `search_bonds_by_issuer(issuer_id: str) -> list[dict]`（自动排除转债/ABS）
    - `resolve_pasted_tokens(tokens: list[str]) -> dict`（返回 `matched[]`, `ambiguous[]` 含候选列表, `unrecognized[]`）
    - `extract_raw(query)`：封装复用 `signing.py`（`device_id`/`v`/`qIntl` MD5 请求签名）、`client.py`、`collector.py`、`valuation.py` 与 `workflow/dm_source.py`，走纯 HTTP 并发限速流式拉取单券基本要素、每日估值、逐笔成交（**不写中间文件**）；检测 401/403/验证码响应特征时先尝试一次 `login_headless` 静默刷新，仍失败或遇验证码则立即抛出 `DMAuthRequiredError`；
    - `transform_data(raw, query) -> NormalizedBatch`：调用 Plan 1 `backend/app/db/dedup.py::assign_dedup_hashes` 为 `dm_trades` 生成幂等 `dedup_hash`；若 `market in ('SH','SZ','BJ')` 自动按日聚合生成 `dm_exchange_daily`；按需产出 `bonds` 与 `dm_valuations`；当 `channel_mode == 'DM_ONLY'` 时生成近似 `historical_outstanding`（`is_approx=1`, `source_label='DM发行规模近似'`）。

#### 2. 简明 TDD 核心用例清单（Red → Verify）
- **测试文件**：`tests/backend/test_dm_provider_and_cdp.py`
  1. `test_zero_playwright_selenium_or_keyring_imports()`：静态审计 `backend/app/` 不包含 `playwright`/`selenium`/`puppeteer`/`keyring` 导入。
  2. `test_dm_credentials_storage_uses_restricted_0600_or_dpapi(tmp_path)`：验证凭证写入 `get_data_dir()` 下受限文件（macOS/Linux `stat.st_mode & 0o777 == 0o600`；Windows 路径 mock 验证调用 `CryptProtectData`/`CryptUnprotectData`），且 `get_dm_credential_summary()` 永不泄露明文密码。
  3. `test_headless_cdp_autofills_selectors_and_uses_bootstrap_flags(monkeypatch, tmp_path)`：mock `subprocess.Popen` 与原生 CDP WebSocket，断言启动参数必含 `--headless=new`、`--user-data-dir=<BOND_OBS_DATA_DIR>/dm-chrome-profile`、`--remote-debugging-port=<free_port>` 与 `--host-resolver-rules`（复用 `browser_bootstrap.py`），且 CDP 指令准确操作 `#inputUsername`、`#inputPassword`、`#approve-privacy` 并提取 Cookie。
  4. `test_headless_captcha_or_timeout_escalates_to_visible_browser_with_same_profile(monkeypatch, tmp_path)`：模拟无头登录检测到验证码或超时，断言抛出 `DMAuthRequiredError` 并在人工接管时以**无 `--headless=new`** 且**相同 `--user-data-dir`** 拉起可见独立 Chrome 窗口。
  5. `test_dm_http_preserves_signing_md5_and_streams_without_temp_files(mock_http, tmp_path)`：验证 `DMProvider.extract_raw` 复用 `signing.py` 注入 `device_id`/`v`/`qIntl` MD5 签名参数、全程零中间落盘文件，且模拟 `401`/`403`/验证码响应在无头刷新失败后 100% 抛出 `DMAuthRequiredError`。
  6. `test_dm_transform_dedup_exchange_aggregation_and_token_resolution()`：输入含同秒 3 笔同报价成交的交易所原始载荷，断言 `dm_trades` 生成 3 个唯一幂等 `dedup_hash`，`dm_exchange_daily` 准确聚合日均净价、面额、金额与 `trade_count`；同时验证 `resolve_pasted_tokens` 准确分流 `matched` / `ambiguous` / `unrecognized`。
- **Verify 命令**：
  ```bash
  pytest tests/backend/test_dm_provider_and_cdp.py -v
  ```

#### 3. 定性 + 定量验收标准表

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 彻底摒弃 Playwright 与 `keyring`；完整复用 `signing.py` MD5 签名、`client.py`、`browser_bootstrap.py`、`collector.py`、`valuation.py` 与 `dm_source.py` 且去除中间文件落盘；日常以无头 Chrome + 原生 CDP 自动填表无感登录，仅遇验证码/风控/超时才切同一 Profile 的可见独立窗口；凭证本机受限加密存储。 | 1. 生产代码 `playwright\|selenium\|puppeteer\|keyring` 静态扫描命中数 = `0`；<br>2. 凭证落盘权限（Unix `0600` / Win DPAPI 调用）合规率 = `100%`，明文密码回显次数 = `0`；<br>3. 默认无头启动包含 `--headless=new` + 独立 `--user-data-dir` + `--host-resolver-rules` 命中率 = `100%`，风控回退可见窗口复用同一 Profile 命中率 = `100%`；<br>4. HTTP 请求携带 `signing.py` `device_id`/`v`/`qIntl` MD5 签名覆盖率 = `100%`，中间落盘文件数 = `0`；<br>5. 同秒 3 笔成交重跑 2 次 `dedup_hash` 交集 = `3`，交易所日聚合 `trade_count` 误差 = `0`。 |

---

### Task 2.3 · Wind 跨平台适配器（增量改造 Win COM `DispatchEx` + 新增 Mac AppleScript `b_*` 20行/批）+ 降级与补缺

- **任务定位**：`准施工级` ｜ **前置依赖**：`Task 2.1`（与 `Task 2.2` 并行）
- **对应 Spec**：`G3(R3.2)`、`G2(R2.3)`

#### 1. 精确文件与核心类/函数签名
- **既有仓库内核复用与增量改造清单（严禁推倒重写）**：
  - 增量改造 `workflow/vendor/wind_excel_fetch/excel.py` 与 `workflow/wind_source.py`：
    - Windows COM 启动从 `Dispatch('Excel.Application')` 改为 `win32com.client.DispatchEx('Excel.Application')` + 工作线程 `pythoncom.CoInitialize()` / `finally` 中 `pythoncom.CoUninitialize()`；
    - 完整保留既有 `WDF.Addin` 加载项校验、`verify_control` 正对照校验、3 秒稳态等待逻辑与错误码分类；
    - **显式保留并校验 `b_dq_amount` 元 → 万元（除以 `10000`）换算口径**；
  - 行权余额与口径归一化直接复用 `workflow/exercise_balance.py` 与 `workflow/normalize.py`。
- `backend/app/providers/wind_base.py`
  - `class WindDriverUnavailableError(RuntimeError)`
  - `class BaseWindDriver(ABC)`：`probe() -> ProviderHealth`, `fetch_interbank_daily(bond_code: str, dates: list[str]) -> list[dict]`, `fetch_historical_outstanding(bond_code: str, dates: list[str]) -> list[dict]`
  - `parse_wind_cell_value(val: Any) -> float | None`：将 Wind 空值、`#N/A`、`None`、`"--"` 统一归一化为 `None`（绝不写入 `0` 或字符串）。
  - `convert_yuan_to_wan(raw_amount_yuan: float | None) -> float | None`：对 Wind `b_dq_amount`（元）显式执行 `/ 10000.0` 换算为万元（`None` 保持 `None`）。
- `backend/app/providers/wind_win.py`（Windows COM 隔离驱动，增量封装 `workflow/vendor/wind_excel_fetch/excel.py`）
  - `class WindowsComWindDriver(BaseWindDriver)`：
    - `_excel_session()` 上下文管理器：入口 `pythoncom.CoInitialize()` + `win32com.client.DispatchEx("Excel.Application")`（`Visible=False`, `DisplayAlerts=False`）；校验 `WDF.Addin` 已加载；记录窗口关联 PID；`finally` 中关闭工作簿、`Quit()`、`del` 引用、`pythoncom.CoUninitialize()` 并校验子进程退出；
    - 复用 `verify_control` 正对照校验、3 秒稳态等待与既有错误码分类；严禁调用 `GetActiveObject`。
- `backend/app/providers/wind_mac.py`（新增 macOS 原生 AppleScript 驱动，严格对齐 Spec 附录实机探测结论）
  - `class MacOsAppleScriptWindDriver(BaseWindDriver)`：
    - `BATCH_SIZE = 20`（严格 20 行/批）、`STABLE_SECONDS = 3.0`（连续稳定 3 秒无 `#N/A` / `Retrieving` / 数值跳变再读取）；
    - `_build_b_formulas(bond_code, batch_dates)`：生成经 macOS 实机验证零误差的 `b_*` 直调公式（与 Windows 端指标口径一致）；
    - `_run_osascript(script: str, timeout: int = 90) -> str`：捕获未授予 Automation 权限错误（`-1743`）并给出明确系统设置引导。
- `backend/app/providers/wind_provider.py`
  - `class WindProvider(BaseProvider)`：按 `sys.platform` 自动路由 `WindowsComWindDriver` / `MacOsAppleScriptWindDriver`（其他平台或探测失败返回 `available=False`）；
  - `transform_data(raw, query) -> NormalizedBatch`：
    - `wind_interbank_daily`：显式调用 `convert_yuan_to_wan` 将 `b_dq_amount`（元）除以 `10000` 转为 `amount_wan`（万元），结合 `workflow/normalize.py` 完成口径归一化；当日三指标全为 `None` → 写入 `fetch_status='NO_TRADE'`, `avg_clean_price=None`, `face_volume_wan=None`, `amount_wan=None`；有任意有效值 → 写入 `fetch_status='OK'`；
    - `historical_outstanding`：复用 `workflow/exercise_balance.py` 计算行权后存量余额，写入 `is_approx=0`、`source_label='Wind Excel'`。
- **macOS 打包权限**：更新 `src-tauri/Info.plist`（或打包模板）声明 `NSAppleEventsUsageDescription`。

#### 2. 简明 TDD 核心用例清单（Red → Verify）
- **测试文件**：`tests/backend/test_wind_drivers.py`
  1. `test_win_com_driver_uses_coinitialize_dispatchex_and_preserves_wdf_control(monkeypatch)`：mock `pythoncom` 与 `win32com.client`，断言按序调用 `CoInitialize → DispatchEx("Excel.Application") → WDF.Addin 校验 → verify_control → Quit → CoUninitialize`，且即使中途抛异常也必执行 `CoUninitialize`，零调用 `GetActiveObject`，错误码分类与 3 秒稳态保留。
  2. `test_mac_applescript_batches_20_rows_and_waits_3s_stability(monkeypatch)`：输入 45 个交易日，mock `osascript` 返回前两次含 `#N/A`、后连续稳定 3 秒，断言恰好拆为 3 批（20 + 20 + 5）且均使用 `b_*` 公式，最终结果零 `#N/A`。
  3. `test_mac_permission_denied_returns_actionable_error(monkeypatch)`：模拟 `osascript` 返回 `-1743` 授权拒绝，断言抛出含系统设置引导的 `WindDriverUnavailableError`。
  4. `test_wind_transform_converts_b_dq_amount_yuan_to_wan_and_emits_no_trade()`：输入 `b_dq_amount = 125_000_000.0`（元）的成交日与无成交日（含 `None`/`"--"`/`#N/A`），断言成交日 `fetch_status='OK'` 且 `amount_wan == 12500.0`（精准 ÷ 10000），无成交日 `fetch_status='NO_TRADE'` 且三数值列全为 `None`，直接写入 Plan 1 SQLite 通过 CHECK 约束。
  5. `test_wind_backfill_reuses_exercise_balance_and_upgrades_is_approx(golden_db)`：复用 `workflow/exercise_balance.py` 与 `workflow/normalize.py` 生成存量批次，对 `240531.SH`（原 `is_approx=1`）写入 Wind 精确存量后，断言同 `(bond_code, trade_date)` 记录升级为 `is_approx=0`、`source_label='Wind Excel'`，无重复行。
- **Verify 命令**：
  ```bash
  pytest tests/backend/test_wind_drivers.py -v
  ```

#### 3. 定性 + 定量验收标准表

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| Windows COM 增量改造自 `wind_excel_fetch/excel.py` 与 `wind_source.py`，与用户日常 Excel 物理隔离且零僵尸进程，完整保留 `WDF.Addin`、`verify_control`、3 秒稳态与错误码分类；macOS AppleScript 按 20 行/批 + 稳定 3 秒执行 `b_*` 公式；`b_dq_amount` 元→万元（÷10000）换算与行权余额归一化口径 100% 一致；`NO_TRADE` 严格空值落库，事后补缺精准升级 `is_approx=1`。 | 1. `wind_win.py` 中 `GetActiveObject` 出现次数 = `0`，`CoInitialize`/`CoUninitialize`/`DispatchEx`、`WDF.Addin` 与 `verify_control` 覆盖率 = `100%`；<br>2. `wind_mac.py` `BATCH_SIZE == 20`、`STABLE_SECONDS >= 3.0`，45 日任务分批数 `== 3`，落盘 `#N/A` 数量 = `0`；<br>3. `b_dq_amount` 元→万元（÷ 10000）换算测试误差 = `0`；<br>4. `NO_TRADE` 行数值列非空数 = `0`；补缺升级后 `240531.SH` `is_approx=1` 残留行数 = `0`。 |

---

### Task 2.4 · 单活持久化导入引擎、断点续传状态机、执行前预估器 + Wind 模板校验导入器

- **任务定位**：`准施工级` ｜ **前置依赖**：`Task 2.1`, `Task 2.2`, `Task 2.3`
- **对应 Spec**：`G3(R3.1/R3.2/R3.3/R3.4)`

#### 1. 精确文件与核心类/函数签名
- `backend/app/services/import_estimator.py`
  - `estimate_import_plan(conn, bond_metas: list[dict], date_start: str, date_end: str, channel_mode: Literal["DM_WIND","DM_ONLY"], backfill_wind_gaps: bool) -> PlanEstimateResult`：
    - 纯只读、不写库、不占单活锁；调用 `backend/app/providers/gap_planner.py::compute_bond_gap` 汇总 `counts`（`FULL`/`INCREMENTAL`/`WIND_GAP_ONLY`/`SKIP`）、`estimated_rows`、`estimated_bytes`、`estimated_seconds`（含 DM 与 Wind 分项耗时）、`risk_level: Literal["LOW","WARN","HIGH"]`（如 `> 500` 只或 `> 1800s` 为 `HIGH`）及逐券明细 `items[]`。
- `backend/app/services/import_engine.py`（直接读写 Plan 1 `import_plans` 与 `import_plan_items`）
  - `class ActivePlanConflictError(RuntimeError)`（映射 HTTP `409`）
  - `class ImportPlanEngine`：
    - `get_active_plan(conn) -> dict | None`：查询 `status IN ('RUNNING','PAUSED_CAPTCHA','PAUSED_USER')` 的唯一活跃方案及逐券统计。
    - `create_and_start_plan(request) -> dict`：事务内插入 `import_plans(status='RUNNING', ...)` 与 `import_plan_items`；若触发 `idx_import_plans_single_active` 唯一冲突抛出 `ActivePlanConflictError`；启动后台单活执行线程。
    - `_run_loop(plan_id: str)`：按序处理 `PENDING` 券 → 标 `RUNNING` → 调用 `DMProvider` +（条件）`WindProvider` → **单事务原子落库业务表 + 置 `import_plan_items.status='DONE'` + 写 `checkpoint_json` + 递增 `completed_bonds`**；
      - 遇 `DMAuthRequiredError`（在 `DMProvider` 尝试无头静默刷新后仍需人工验证时）：当前券回退 `PENDING`（保留已完成子步骤于 `checkpoint_json`），方案置 **`PAUSED_CAPTCHA`** 并回调触发 `DMCDPSessionManager.launch_auth_browser`（以可见独立 Chrome 窗口复用同一 `--user-data-dir`）；
      - 遇人工暂停信号：当前券落库后方案置 **`PAUSED_USER`**；
      - 遇单券解析/网络异常：该券置 `FAILED`（写 `error_message`，递增 `failed_bonds`），**不回滚已 `DONE` 券**，继续跑后续券；
      - 队列跑完：`failed_bonds == 0` → 方案置 **`COMPLETED`**（释放锁）；`failed_bonds > 0` → 方案置 **`PAUSED_USER`**（保持单活锁，供用户“仅重试失败项”或“放弃方案”）。
    - `pause_plan(plan_id)` / `resume_plan(plan_id)` / `retry_failed_items(plan_id)`（将 `FAILED` 项重置为 `PENDING` 并恢复 `RUNNING`）/ `abandon_plan(plan_id)`（置 `ABANDONED` 释放锁）。
    - `subscribe_events(plan_id) -> AsyncIterator[dict]`：推送结构化进度事件（进度计数、当前券、Wind 批次、日志行、状态变更）。
- `backend/app/services/wind_template_importer.py`
  - `generate_wind_template(fmt: Literal["xlsx","csv"]) -> bytes`：生成含明确表头、示例说明与 `fetch_status` 合法值提示的标准补数模板（支持 `wind_interbank_daily` 与 `historical_outstanding`）。
  - `validate_wind_template(conn, file_path: Path, fmt: Literal["xlsx","csv"]) -> WindTemplatePreview`：
    - 校验列头、日期格式、数值合法性、`NO_TRADE` 行数值全空规则、重复行统计；
    - **铁律校验**：将文件内所有 `bond_code` 与本地 `bonds` 主表做集合差集；只要 `blocked_unknown_bonds` 非空，强制 `can_commit = False`；通过时生成 15 分钟 TTL `preview_token`。
  - `commit_wind_template(conn, preview_token: str) -> dict`：单事务 `UPSERT` 写入 `wind_interbank_daily` 与 `historical_outstanding`（遇 `is_approx=1` 自动升级为 `is_approx=0`、`source_label='Wind Template'`）。

#### 2. 简明 TDD 核心用例清单（Red → Verify）
- **测试文件**：`tests/backend/test_import_engine_and_template.py`
  1. `test_single_active_plan_lock_blocks_second_plan(golden_db)`：创建第一个 `RUNNING` 方案后再次调用 `create_and_start_plan` 必抛 `ActivePlanConflictError`；调用 `abandon_plan` 后允许新建。
  2. `test_per_bond_atomic_commit_and_captcha_pause_resume(golden_db)`：5 只券方案在第 3 只券模拟抛出 `DMAuthRequiredError`，断言前 2 只已入库且 `status='DONE'`、方案转 `PAUSED_CAPTCHA`；人工过验证后调用 `resume_plan` 从第 3 只无缝跑完至 `COMPLETED` 且无重复脏行。
  3. `test_partial_failure_keeps_lock_and_retry_failed_recovers(golden_db)`：第 2 只券模拟单券网络失败，断言其余 4 只成功入库、方案保持 `PAUSED_USER`（持锁、`failed_bonds==1`）；调用 `retry_failed_items` 仅重跑第 2 只并成功转 `COMPLETED`。
  4. `test_estimator_is_readonly_and_flags_high_risk(golden_db)`：调用 `estimate_import_plan` 传入 600 只券，断言返回 `risk_level == 'HIGH'` 且 `import_plans` 表行数仍为 `0`。
  5. `test_wind_template_blocks_100_percent_on_unknown_bond(golden_db, tmp_path)`：模板中混入 1 只本地不存在代码 `999999.IB`，断言 `validate_wind_template` 返回 `can_commit == False`、`blocked_unknown_bonds == ['999999.IB']`，尝试 `commit` 抛出拒绝异常且库零变更。
  6. `test_wind_template_commits_and_upgrades_approx(golden_db, tmp_path)`：合法模板补齐 `240531.SH` 精确存量与 `232480007.IB` 缺失日量价（含 1 个 `NO_TRADE` 日），断言提交成功且 `240531.SH` 对应日期 `is_approx` 由 `1` 变为 `0`。
- **Verify 命令**：
  ```bash
  pytest tests/backend/test_import_engine_and_template.py -v
  ```

#### 3. 定性 + 定量验收标准表

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 单活锁由 SQLite 唯一索引与服务层双重兜底；逐券原子提交确保断网、强杀或风控暂停零丢数、零重复；执行前预估准确反映体量与耗时且不占锁；Wind 模板补数遇本地无券 100% 拦截，合法文件平滑升级近似值。 | 1. 活跃方案存在时二次创建拦截率 = `100%`（抛 `ActivePlanConflictError`）；<br>2. 第 3 只券触发风控暂停后前 2 只已落库保留率 = `100%`，续跑后总完成数 = `5/5`、重复行数 = `0`；<br>3. `estimate_import_plan` 写入 `import_plans` 行数 = `0`；<br>4. 含未收录券模板 `can_commit == False` 拦截率 = `100%`，数据库变更行数 = `0`。 |

---

### Task 2.5 · FastAPI `/api/import/*` 与 `/api/settings/dm|wind` 路由挂载

- **任务定位**：`准施工级` ｜ **前置依赖**：`Task 2.4`
- **对应 Spec**：`G3(R3.1~R3.4)`、`G5(R5.1/R5.2)`

#### 1. 精确文件与核心路由清单
- **挂载点**：在 Plan 1 `backend/app/main.py::create_app`（若阶段一实际入口为 `backend/server.py`，按 §0 复核结果同步挂载）注册以下两个路由模块，**100% 复用 `backend/app/security.py::LocalSecurityMiddleware`（`X-Local-Token` + `ALLOWED_ORIGINS_REGEX`）**：
- `backend/app/routers/import_router.py`（前缀 `/api/import`）：
  - `POST /api/import/search/issuers` → 按关键词搜 DM 发行人
  - `POST /api/import/search/bonds` → 按发行人或批量粘贴解析（返回 `matched` / `ambiguous` / `unrecognized` + 本地覆盖区间）
  - `POST /api/import/plans/estimate` → 执行前体量/耗时/风险预估（纯只读）
  - `GET  /api/import/plans/active` → 查询当前活跃方案与逐券状态（驱动单活横幅与侧栏状态点）
  - `POST /api/import/plans` → 创建并启动方案（单活锁冲突返回 `409 Conflict`）
  - `GET  /api/import/plans/{plan_id}/events` → SSE 实时进度与日志流（`text/event-stream`，同步提供 `GET /api/import/plans/{plan_id}` 供轮询兜底）
  - `POST /api/import/plans/{plan_id}/pause` | `resume` | `retry-failed` | `abandon` → 状态机控制接口
  - `GET  /api/import/wind-template/download?format=xlsx|csv` → 下载标准补数模板
  - `POST /api/import/wind-template/validate` → 上传预检（`multipart/form-data`）
  - `POST /api/import/wind-template/commit` → 凭 `preview_token` 原子入库
  - `POST /api/import/curves/sync` → **公共基础设施次操作「从官网更新中债曲线」**（**阶段二即启用**，直连中债官网公开 HTTP 触发 `ChinaBondProvider`，**纯 DM 无 Wind 用户同样可用**；区别于阶段三启用的主操作 `POST /api/public-infra/sync`「从云端同步日历与基准曲线」）
- `backend/app/routers/settings_sources.py`（前缀 `/api/settings`）：
  - `GET  /api/settings/dm/status` → 返回本机 DM 账号配置状态（脱敏账号名、是否已保存密码、最近有效会话时间、独立 Profile 路径）
  - `POST /api/settings/dm/credentials` → **“保存并测试连接”**：将 DM 账号密码保存至 `backend/app/paths.py` 应用数据目录下的系统受限加密文件（macOS/Linux `0600` / Windows 原生 DPAPI，不用 `keyring`），并立即执行无头 Chrome（`--headless=new`）+ 原生 CDP 自动填表登录校验连接；若命中验证码/风控/超时，返回结构化 `requires_manual_auth: true` 引导切换可见独立浏览器过验证（永不回显明文密码）
  - `POST /api/settings/dm/auth-browser` → 人工兜底：拉起可见独立 `--user-data-dir` Chrome 窗口通过原生 CDP 过验证码/刷新会话
  - `DELETE /api/settings/dm/session` → 清除本机 DM 加密凭证与会话
  - `GET  /api/settings/wind/status` → 探测当前 OS Wind 驱动状态（`win_com` / `mac_applescript` / `none` 及诊断提示）

#### 2. 简明 TDD 核心用例清单（Red → Verify）
- **测试文件**：`tests/backend/test_api_import.py`
  1. `test_import_and_settings_routes_enforce_local_token_and_origin()`：无 `X-Local-Token` 或非法 `Origin` 请求 `/api/import/plans/active`、`/api/settings/dm/credentials`、`/api/settings/wind/status` 均返回 `403`。
  2. `test_save_and_test_dm_credentials_endpoint_headless_and_captcha_signal()`：调用 `POST /api/settings/dm/credentials` 验证本机加密落盘与无头 CDP 登录测试返回 `200` 且响应不含明文密码；模拟无头触发验证码时返回 `requires_manual_auth: true` 而不报错崩溃。
  3. `test_create_plan_returns_409_when_active_plan_exists()`：存在活跃方案时 `POST /api/import/plans` 返回 `409` 及当前活跃 `plan_id`。
  4. `test_wind_template_download_validate_commit_http_flow()`：完整走通 `download → validate(含未知券返回 can_commit=false) → validate(合法文件) → commit(200)`。
  5. `test_import_background_run_does_not_block_observatory_query()`：后台采集运行期间并发请求 `POST /api/observatory/basket/query`，断言正常返回 `200` 且延迟 `< 200ms`。
  6. `test_curves_sync_secondary_endpoint_works_without_wind()`：在无 Wind 驱动环境下 mock 中债官网 HTTP，调用 `POST /api/import/curves/sync` 返回新增曲线行数并验证落库 `curve_registry` 与 `benchmark_curves`。
- **Verify 命令**：
  ```bash
  pytest tests/backend/test_api_import.py -v
  ```

#### 3. 定性 + 定量验收标准表

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 全部采集与数据源配置接口无缝融入 Plan 1 FastAPI 安全边界；新增 `POST /api/settings/dm/credentials` 跑通保存加密凭证与无头测试连接；次操作 `POST /api/import/curves/sync` 清晰分层并在无 Wind 环境下可用；单活锁通过 HTTP `409` 清晰暴露；后台采集与看板查询并发不互锁。 | 1. 无 Token / 外部 Origin 拦截率 = `100%`（HTTP `403`）；<br>2. `POST /api/settings/dm/credentials` 明文密码回显次数 = `0`，验证码信号返回准确率 = `100%`；<br>3. 单活冲突返回 HTTP `409` 准确率 = `100%`；<br>4. 采集运行期间 `POST /api/observatory/basket/query` 成功率 = `100%`、延迟 `< 200ms`；<br>5. `pytest tests/backend/test_api_import.py` 全部通过，退出码 `0`。 |

---

### Task 2.6 · 前端 4 步导入向导、重名人工确认、单活横幅、Wind 补数抽屉、DM/Wind 与公共设施同步设置卡

- **任务定位**：`弹性接缝`（30% 弹性区：具体子组件拆分、状态管理与 CSS 类名在开工前 5 分钟按阶段一实际代码库重基线）
- **前置依赖**：`Task 2.5`（前端骨架可基于 API 契约先行开发）
- **对应 Spec**：`G3(R3.1~R3.4)`、`G1(R1.2)`、`G5(R5.1)`（T1 强约束双皮肤与零 T4 残留）

#### 1. 精确挂载槽位与模块职责（对齐 Plan 1 Task 1.5 / 1.7）
- **API 适配扩展**：`site/app/src/adapters/localApiAdapter.js` 新增 `searchDmIssuers`、`searchDmBonds`、`estimateImportPlan`、`getActiveImportPlan`、`createImportPlan`、`controlImportPlan(planId, action)`、`subscribeImportEvents`、`downloadWindTemplate`、`validateWindTemplate`、`commitWindTemplate`、`getDmStatus`、`saveAndTestDmCredentials`、`launchDmAuthBrowser`、`clearDmSession`、`getWindStatus`、`syncChinaBondCurves`（复用已有 `X-Local-Token` 注入逻辑）。
- **替换阶段一占位槽位**：在 `DesktopShell.jsx` 中将 `ImportPlaceholderPage.jsx` 替换为 `site/app/src/pages/ImportPage.jsx`，并在顶部/侧栏联动单活状态点：
  - `ActivePlanBanner`（T1）：消费 `GET /api/import/plans/active`；当存在 `RUNNING` / `PAUSED_CAPTCHA` / `PAUSED_USER` 方案时常驻显示，支持“过验证并续跑”/“继续续传”/“仅重试失败项”/“放弃方案”，持锁期间禁用新建向导提交。
  - `Step1BondSelector`（T2）：发行人实时搜索 vs 批量粘贴双入口；重名项（`ambiguous`）候选点选确认区 + 未识别项标红；同屏按成交量/天数/节点剩余期限筛选与本地覆盖区间列。
  - `Step2ChannelConfig`（T1）：周期快捷选择 + 自定义区间；`DM_WIND` vs `DM_ONLY` 互斥单选卡片（探测无 Wind 时清晰提示优雅降级）；独立复选框 `backfill_wind_gaps`（补齐已有日期 Wind 缺口）。
  - `Step3EstimateConfirm`（T1）：4 项 KPI（券数分类、预估体量、预估耗时、风险预警），支持临时移出单券并实时调用 `/api/import/plans/estimate` 重算。
  - `Step4ExecutionPanel`（T2）：总进度条、当前券与 Wind 批次进度、滚动日志区、“暂停并保留断点”/“仅重试失败项”操作。
  - `WindTemplateDrawer`（T2）：下载 `.xlsx`/`.csv` 模板、拖拽上传预检、高亮 `blocked_unknown_bonds` 拦截清单（有拦截时禁用提交按钮）与确认入库。
- **扩展阶段一设置页槽位**：在 `site/app/src/pages/SettingsPage.jsx` 新增数据源与公共基础设施卡片（保持零管理员元素）：
  - **DM 账号密码与无感登录卡**：保留 DM 账号密码表单（用户名 + 密码输入，永不回显已存明文密码）与 **“保存并测试连接”** 主按钮（调用 `POST /api/settings/dm/credentials`，后台无头静默登录测试）、“清除登录态”按钮；明确标注“账号密码与会话仅加密存储于本机受限目录”；仅当测试连接或采集返回验证码/风控信号时，醒目展示 **“打开独立浏览器过验证”** 兜底按钮（调用 `POST /api/settings/dm/auth-browser`）。
  - **Wind 跨平台驱动探针卡**：展示 `win_com` / `mac_applescript` / `none` 状态、诊断指引与重测按钮。
  - **公共基础设施同步卡（双按钮明确分层）**：
    - **主操作「从云端同步日历与基准曲线」**：对应 `/api/public-infra/sync`（**阶段三启用**；阶段二渲染为明确分层占位状态并标注“阶段三接入云端后启用”，禁用点击、不暴露任何管理员字段）；
    - **次操作「从官网更新中债曲线」**：对应 `POST /api/import/curves/sync`（**阶段二即启用**，直连中债官网公开 HTTP，**纯 DM 无 Wind 用户同样可用**；异步进度与结果通过阶段一统一 Toast/Banner 反馈，严禁 `alert()`）。

#### 2. 简明 TDD 核心用例清单（Red → Verify）
- **测试文件**：`site/app/tests/import-wizard.test.mjs` & `tests/e2e/phase2-ingestion.spec.mjs`
  1. `test_active_plan_banner_locks_new_plan_creation()`：mock 存在 `PAUSED_CAPTCHA` 方案，断言顶部横幅可见、“过验证并续跑”与“放弃方案”按钮可用、新建方案提交按钮禁用。
  2. `test_step1_ambiguous_bond_requires_manual_resolution()`：粘贴含重名简称与无效代码文本，断言重名项渲染候选点选控件、未识别项标红且不进入提交清单。
  3. `test_step2_mutual_exclusive_channel_and_backfill_toggle()`：切换 `DM_WIND` ↔ `DM_ONLY` 互斥生效；勾选 `backfill_wind_gaps` 正确透传至 `estimateImportPlan` 入参。
  4. `test_step3_remove_bond_recalculates_estimate()`：在预估页点击移出 1 只券，断言触发重算并实时更新券数与预估耗时。
  5. `test_wind_template_drawer_disables_commit_on_unknown_bonds()`：上传含未收录券响应，断言展示未收录代码清单且“确认入库”按钮 `disabled === true`。
  6. `test_settings_dm_credentials_form_and_public_infra_two_tier_buttons()`：验证设置页 DM 账号密码表单提交 `POST /api/settings/dm/credentials`（遇 `requires_manual_auth` 时呈现独立浏览器过验证入口）；验证公共基础设施卡同时区分主操作「从云端同步日历与基准曲线」（阶段二禁用占位）与次操作「从官网更新中债曲线」（阶段二可用并调用 `POST /api/import/curves/sync`，无 Wind 环境亦可触发）。
  7. `test_phase2_dual_theme_and_zero_t4_artifacts()`：切换 `claude-paper` ↔ `codex-crisp` 验证导入页与设置页全组件走 CSS 变量，静态扫描构建产物零 `.sim-bar` / `.tier-legend` / `alert(` / 管理员元素。
- **Verify 命令**：
  ```bash
  cd site/app && npm test && npm run build:local
  ! grep -rnE "sim-bar|tier-legend|alert\(|云端发布控制台|管理员口令" site/app/dist-local/
  npx playwright test tests/e2e/phase2-ingestion.spec.mjs
  ```

#### 3. 定性 + 定量验收标准表

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 4 步向导、单活横幅、Wind 补数抽屉、DM 账号密码无感登录卡、Wind 探针卡与公共基础设施双按钮分层卡无缝融入阶段一双皮肤与极简导航体系，交互防呆清晰，无任何线稿 T3/T4 占位或演示脚手架残留。 | 1. 前端单测与 Playwright E2E 通过率 = `100%`；<br>2. `dist-local/` 对 `sim-bar\|tier-legend\|alert(\|云端发布控制台` 扫描命中数 = `0`；<br>3. 存在活跃方案时新建提交按钮 `disabled` 覆盖率 = `100%`；<br>4. 含未收录券 Wind 模板预检后“确认入库”按钮可点击次数 = `0`；<br>5. 设置页公共基础设施主/次按钮分层明确，纯 DM 无 Wind 状态下「从官网更新中债曲线」可点击成功率 = `100%`。 |

---

## 4. 阶段二收官验收矩阵（对照 Spec §4 标志 1～3）

全部 7 项验收项（映射 Spec §4 阶段二全部 3 条收官标志 + T1/T4 视觉与隔离审计）均为 **PASS**，方可结项进入阶段三：

| 验收项 ID | 挂钩 Spec §4 收官标志 & 需求 | 映射任务 | 可执行验证步骤 | 通过标准（PASS 判据） |
| :--- | :--- | :---: | :--- | :--- |
| **P2-AC-01** | **标志 1** · 原生无感登录与真实采集全链路（`R3.1`, `R3.3`, `R2.3`, `R5.1`） | `2.1`, `2.2`, `2.4`, `2.5`, `2.6` | 在设置页填写 DM 账号密码并点击“保存并测试连接”（无头 CDP 静默登录，不弹浏览器窗口），经“发行人搜索 + 批量粘贴（含重名项）”选券 → Step 3 移出 1 只重算 → 采集至 `COMPLETED` → 切至分析看板与数据集浏览器检视，并点击次操作「从官网更新中债曲线」。 | 全链路零报错；日常登录零弹窗且凭证加密落盘；9 表按源分表准确落库；看板走势/逐笔/筹码与数据集浏览器 9 表分 Tab 立即可查；中债基准曲线同步成功。 |
| **P2-AC-02** | **标志 2** · Wind 双端实机自动驱动与口径一致（`R3.2`） | `2.3`, `2.4`, `2.5` | 在装有 Excel + Wind 的 Windows（同时打开日常办公 Excel）与 macOS 实机分别执行 `DM_WIND` 采集，并核对 `b_dq_amount` 入库 `amount_wan` 换算值。 | 双端均成功落库银行间日量价与精确存量，`b_dq_amount` 元→万元（÷10000）换算误差 = `0`；Win 日常 Excel 零干扰且退出后僵尸 `EXCEL.EXE` 数 = `0`；Mac 授权提示清晰、`b_*` 20行/批 3秒稳定、入库 `#N/A` 数 = `0`。 |
| **P2-AC-03** | **标志 2** · 无 Wind 降级、纯 DM 更新中债曲线与事后补齐闭环（`R3.2`, `R2.3`, `R5.1`） | `2.1`, `2.3`, `2.4`, `2.6` | ① 在无 Wind 环境用 `DM_ONLY` 拉取含无成交日样本区间并点击次操作「从官网更新中债曲线」，核对 `is_approx=1` 与看板口径提示；② 切至有 Wind 勾选 `backfill_wind_gaps` 重跑；③ 同参数再预估一次。 | ① 降级零报错、中债曲线独立更新成功且看板提示准确；② `is_approx` 由 `1 → 0`，无成交日写 `NO_TRADE` 且三数值列 `NULL`，看板停止报警；③ 第三次预估待补 Wind 日数 = `0`（`OK`/`NO_TRADE` 100% 跳过）。 |
| **P2-AC-04** | **标志 3** · DM 风控暂停、可见浏览器人工接管与断网续传（`R3.3`） | `2.2`, `2.4`, `2.5`, `2.6` | 5 只券方案跑完 2 只后触发 DM 401/验证码，确认无头静默刷新失败后自动转 `PAUSED_CAPTCHA` 并弹出同一 `--user-data-dir` 的可见独立 Chrome 窗口过验证后一键续跑；另测运行中途断网并强关软件，重启后点击续传。 | 遇风控立即转 `PAUSED_CAPTCHA`，前 2 只已入库不丢，日常浏览器零污染；过验证后从第 3 只无缝续跑至 `COMPLETED`；断网重启后顶部横幅准确恢复断点，重复脏行数 = `0`。 |
| **P2-AC-05** | **标志 3** · 单活任务锁防并发（`R3.3`） | `2.4`, `2.5`, `2.6` | 制造 `PAUSED_USER` 或 `PAUSED_CAPTCHA` 活跃方案，分别通过前端向导与直接 HTTP 调用 `POST /api/import/plans`；随后点击“放弃方案”再新建。 | 锁未释放前前端禁用新建、后端返回 `409 Conflict`（100% 拦截）；放弃转 `ABANDONED` 后立即解锁可正常新建。 |
| **P2-AC-06** | **标志 3** · Wind 缺口模板补数拦截与入库（`R3.4`） | `2.4`, `2.5`, `2.6` | 下载标准 `.xlsx`/`.csv` 模板：① 混入 1 只本地未收录代码上传校验；② 移除未知代码保留缺失日与重复日再次校验并提交。 | ① `can_commit=false` 100% 拦截、列出未收录代码、库零变更；② 重复行跳过、缺失日准确入库且升级覆盖对应 `is_approx=1` 行。 |
| **P2-AC-07** | 线稿置信度与 T4 清理核验（`R1.2`） | `2.6` | 在 `claude-paper` / `codex-crisp` 双皮肤下核验导入页与设置页（含公共基础设施双按钮分层），并执行构建产物静态审计。 | 全部 T1 强约束 100% 命中；生产产物零 `.sim-bar` / `.tier-legend` / `alert()` / T3 假数据 / 管理员元素。 |

---

## 附录：交接与二次修订关注点清单（Revision & Handoff Note）

> **致阶段一完工后回来修订/执行本计划的人或 AI**：阶段一落地过程中，前端目录与少量胶水实现可能微调。请严格对照以下三张表操作——**表 A 一律不许改坏，表 B 按阶段一实情 5 分钟同步修订，表 C 修订完逐条过一遍即可开工**。

### A. 绝对不可改坏的“硬锚点”（Hard Invariants）

| 锚点类别 | 不可妥协的精确约定 | 一旦改坏的后果 |
| :--- | :--- | :--- |
| **统一目录与既有采集内核复用** | 全部新后端模块归口 `backend/app/`（`backend/app/providers/*`、`services/*`、`routers/*`）；**禁止重复造轮子**：中债复用 `workflow/curve_chinabond.py`（`queryTree`/`searchYc`、31 天分段、`check_control`、零 Wind 依赖）；DM 复用 `workflow/vendor/dm_history_mcp/`（`signing.py` `device_id`/`v`/`qIntl` MD5 签名、`client.py`、`browser_bootstrap.py`、`collector.py`、`valuation.py`）与 `workflow/dm_source.py`；Wind 增量改造 `workflow/vendor/wind_excel_fetch/excel.py` 与 `workflow/wind_source.py`，行权余额与归一化复用 `workflow/exercise_balance.py`、`workflow/normalize.py`。 | 重写导致 DM 签名校验失败、中债官网分段/对照回归、Wind 单位口径漂移或包目录分裂。 |
| **9 张独立业务表与关键列** | `bonds`、`dm_trades`（`dedup_hash` 幂等去重）、`dm_valuations`、`wind_interbank_daily`（`fetch_status IN ('OK','NO_TRADE')` + `NO_TRADE` 三数值列全 `NULL`）、`dm_exchange_daily`、`historical_outstanding`（`is_approx IN (0,1)`）、`market_calendar`、`curve_registry`、`benchmark_curves`。 | 混表会导致阶段三云端 Supabase 同步契约破裂；`NO_TRADE` 写 `0` 会污染看板均价与换手率。 |
| **三态分流与补缺规则** | Wind `OK` / `NO_TRADE` 100% 跳过不重拉；仅对未查日与 `historical_outstanding.is_approx=1` 发起补缺；补缺成功后必须升级 `is_approx=1 → 0`。 | 反复重拉无成交日拖垮 Wind 额度，或看板口径告警永不消除。 |
| **单活锁与枚举约束** | 复用 Plan 1 `idx_import_plans_single_active`（`status IN ('RUNNING','PAUSED_CAPTCHA','PAUSED_USER')`）；逐券单事务提交；部分失败保持持锁态直到重试或 `ABANDONED`。 | 多任务并发争抢本机 Excel/Wind COM 或 DM 会话导致死锁与封号。 |
| **DM 无感无头 CDP、受限加密存储与风控接管** | 零 Playwright/Selenium、零 `keyring`；账号密码与会话存于 `backend/app/paths.py::get_data_dir()` 受限加密文件（macOS/Linux `0600` / Windows 原生 DPAPI）；默认 `--headless=new` + 独立 `--user-data-dir` + `--host-resolver-rules` 自动填 `#inputUsername`/`#inputPassword` 勾 `#approve-privacy` 登录；遇验证码/风控/超时才切同一 Profile 可见独立窗口并置 `PAUSED_CAPTCHA` 保断点。 | 安装包暴涨、引入钥匙串跨端权限故障、日常频繁弹浏览器窗口、污染同事浏览器 Cookie 或风控触发后整批进度白跑。 |
| **Wind COM & AppleScript 避坑与单位换算** | Windows 必用 `CoInitialize` + `DispatchEx`（禁 `GetActiveObject`）+ `finally` 释放，保留 `WDF.Addin`/`verify_control`/3 秒稳态/错误码分类；macOS 必含 `NSAppleEventsUsageDescription`、`b_*` 公式、20 行/批、稳定 3 秒读取；双端均在 `transform_data` 与单测显式校验 `b_dq_amount` 元→万元（÷ `10000`）。 | 劫持/关掉同事正在写的 Excel、残留僵尸进程、macOS 读入 `#N/A` 脏数据或成交额放大 10000 倍。 |
| **模板补数无券拦截** | Wind `.xlsx`/`.csv` 模板遇任意 1 只 `bonds` 不存在代码，100% 拦截（`can_commit=false`），绝不写孤儿明细。 | 产生无主表元信息的孤儿行，破坏外键与看板选券一致性。 |

### B. 阶段一完工后大概率需要同步修订的“易变接缝”（Flexible Seams）

| 易变接缝 | 本计划当前假设（来自 Plan 1） | 阶段一完工后需要核对并同步修订的点 |
| :--- | :--- | :--- |
| **FastAPI 入口与路由组织** | `backend/app/main.py::create_app` + `backend/app/routers/*` + `LocalSecurityMiddleware` | 若阶段一实际将入口放在 `backend/server.py` 或调整了统一错误包体结构（如 `{code, message, detail}`），同步更新 `Task 2.5` 挂载文件与错误格式。 |
| **进度推送机制（SSE vs 轮询）** | 首选 SSE（`GET /api/import/plans/{plan_id}/events`）+ 轮询兜底 | 若 Tauri WebView 在 Windows/macOS 下对带自定义 `X-Local-Token` Header 的原生 `EventSource` 支持受限，直接改用 `fetch` 流式读取（`ReadableStream`）或 1s 轻量轮询 `GET /api/import/plans/{plan_id}`。 |
| **前端状态管理与通用组件** | React 原生 Context/Reducer + `localApiAdapter.js` + `ImportPlaceholderPage` / `SettingsPage` | 按阶段一真实状态库（Context / Zustand 等）、Toast/Drawer/Modal/Table 组件 Props 及文件路径，微调 `Task 2.6` 组件树与导入路径。 |
| **公共基础设施同步双按钮衔接** | 主操作「从云端同步日历与基准曲线」（`/api/public-infra/sync`）阶段二禁用占位；次操作「从官网更新中债曲线」（`POST /api/import/curves/sync`）阶段二启用 | 阶段三接入云端后，仅需在 `SettingsPage.jsx` 解除主操作按钮禁用态并绑定 `/api/public-infra/sync`，保留次操作直拉官网入口不变。 |
| **Tauri / PyInstaller 打包依赖** | `backend/bond_observatory_sidecar.spec` + `src-tauri/Info.plist` | 按阶段一实际构建脚本补齐条件依赖：Windows 打包纳入 `pywin32`/`pythoncom`（DPAPI 用系统原生 Win32 API，无需 `keyring`），全平台纳入 `httpx`、轻量 CDP WebSocket 客户端及被复用的 `workflow/` 子模块；macOS 打包管线确认自动打入 `NSAppleEventsUsageDescription`。 |
| **单活锁细粒度状态展示** | 复用 Plan 1 v2 的 `PAUSED_USER` + `failed_bonds > 0` 表达部分失败 | 若阶段一已扩展 `import_plans.status` CHECK 约束（如新增 `FAILED_PARTIAL`），同步对齐枚举；否则严守 v2 约束不无故升版本。 |

### C. 修订后的 7 步自检口诀（改完 2 分钟过一遍）

1. **对目录与既有内核复用**：全部新建后端代码是否统一位于 `backend/app/`（零 `backend/providers/`）？中债 `curve_chinabond.py`、DM `signing.py`（`device_id`/`v`/`qIntl` MD5）与 `browser_bootstrap.py`、Wind `wind_excel_fetch/excel.py` 与 `exercise_balance.py`/`normalize.py` 是否全部复用而非重写？
2. **对表名与列名**：`dm_valuations`、`wind_interbank_daily.fetch_status`、`historical_outstanding.is_approx`、`import_plans.channel_mode`（`DM_WIND`/`DM_ONLY`）是否与阶段一真实 `schema.sql` 一字不差？
3. **对安全与无感登录**：所有新增 `/api/import/*` 与 `/api/settings/*`（含 `POST /api/settings/dm/credentials`）是否都经过阶段一 `X-Local-Token` + `Origin` 中间件？是否零 Playwright、零 `keyring`、使用 `0600`/DPAPI 加密存储、默认 `--headless=new` 自动填表且仅遇风控才弹同 Profile 可见窗口？
4. **对三态、降级与双按钮分层**：`DM_ONLY` 是否零 Wind 调用且写 `is_approx=1`？勾选 `backfill_wind_gaps` 是否 100% 跳过 `OK` 和 `NO_TRADE` 且把 `is_approx=1` 升级为 `0`？次操作「从官网更新中债曲线」是否在纯 DM 无 Wind 环境下可用、且与主操作「从云端同步日历与基准曲线」（阶段三启用）分层清晰？
5. **对单活与断点**：第 N 只券遇风控或断网时，前 N-1 只是否已落库？存在活跃方案时新建请求是否前后端双拦（HTTP `409`）？
6. **对双端驱动与单位换算**：Windows 是否有 `GetActiveObject` 残留、是否保留 `WDF.Addin`/`verify_control`/3 秒稳态？macOS 是否写死了 20 行/批 + 稳定 3 秒 + `NSAppleEventsUsageDescription`？`b_dq_amount` 元→万元（÷ `10000`）是否在 `transform_data` 与单测中显式校验？
7. **对线稿红线**：T1 强约束是否 100% 在 `Task 2.6` 落地，且构建产物对 `.sim-bar` / `.tier-legend` / `alert(` / 假占位数据 / 管理员元素扫描为 `0`？
