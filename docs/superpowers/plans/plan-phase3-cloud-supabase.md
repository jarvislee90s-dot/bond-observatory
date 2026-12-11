# Bond Observatory 阶段三实施计划（70% 准施工级 + 30% 前端弹性接缝 · 云端 Supabase、公共基础设施与管理员发布闭环）

- **计划文件**：`docs/superpowers/plans/plan-phase3-cloud-supabase.md`
- **文档定位**：**70% 准施工级**（云端 9 表/RLS/RPC、Edge Function 鉴权与增量写入、本地同步与 Diff 算法、`supabaseCloudAdapter` 契约、部署保活与收官验收）+ **30% 前端弹性接缝**（设置页管理员解锁卡与独立管理员控制台 UI 动态挂载）+ **开工前 5 分钟 Re-baseline 闸门** + **交接与二次修订关注点清单**。
- **上游基准**：
  - 定稿设计说明书：`docs/superpowers/specs/2026-12-06-local-cloud-architecture-design.md`（v2.3）
  - 交互线稿定稿版：`docs/superpowers/specs/2026-12-06-ui-wireframe-v3.html`（内置 `L1/L2/L3`）
  - 阶段一基准：`docs/superpowers/plans/plan-phase1-local-core.md`（已锁定 `backend/app/` 目录结构、`backend/app/db/schema.sql` 9+3 SQLite 单一真源、`backend/app/paths.py`、`LocalSecurityMiddleware`、冻结的 `ObservatoryAdapter` 契约、`cloudPlaceholderAdapter.js`、`main.cloud.jsx`、`CloudShell` 与 `DesktopShell` 的 `extraNavSlot` Prop）
  - 阶段二基准：`docs/superpowers/plans/plan-phase2-data-ingestion.md`（已锁定本机受限加密凭证存储工具与中债官网直拉次操作 `POST /api/import/curves/sync`）
- **覆盖大目标**：`G5`（`R5.1` 公共基础设施免配置同步、`R5.2` 三端权限隔离与安全加固）、`G6`（`R6.1` 云端公开只读版与稳态运行、`R6.2` 独立管理员控制台与差异化发布），并闭环 `R1.2`（云端物理隔离与双皮肤一致）与 `R2.2`（云端 RPC 聚合与逐笔分页）。
- **准入硬闸门**：**阶段一与阶段二全部收官验收标志必须全部 PASS**，本地 SQLite 9 表真实数据与双端打包已稳定运行，方可启动本阶段编码。

---

## 0. 开工前复核闸门（Re-baseline Gate）

> **核心原则**：**云端 9 表/RLS/RPC、Edge Function 鉴权、Diff 算法与 `supabaseCloudAdapter` 契约 70% 已锁死，开工前只需 5 分钟核对阶段一/二真实产物，重基线 30% 前端 UI 接缝。**

动工编写第一行代码前，执行者按本表完成 5 分钟核对并记录 `阶段二收官 Commit SHA`：

| 复核维度 | 核查对象（阶段一/二真实产物） | 70% 锁死基准 vs 30% 重基线动作 | 阻断条件 |
| :--- | :--- | :--- | :--- |
| **1. 9 张业务表最终 DDL（单一真源）** | `backend/app/db/schema.sql`（核对 Task 1.1 9 表名/列名、可空性、CHECK 约束、主键、复合索引、`fetch_status` 与 `is_approx` 约束） | **锁死**：以阶段一 `backend/app/db/schema.sql` 为单一真源做 Postgres 方言镜像，`bonds`、`dm_trades`、`dm_valuations`、`wind_interbank_daily`、`dm_exchange_daily`、`historical_outstanding`、`market_calendar`、`curve_registry`、`benchmark_curves` 的可空性、CHECK、主键与复合索引 100% 一致地映射至 `001_init.sql`。若阶段二新增列，同步镜像至 Postgres DDL。 | 存在未收敛的临时宽表/混表，或 Postgres DDL 与 `schema.sql` 约束不一致。 |
| **2. 本地 FastAPI 目录、加密存储与安全中间件** | `backend/app/security.py`（`LocalSecurityMiddleware`）、`backend/app/main.py`、`backend/app/paths.py`、阶段二本机受限加密凭证工具、Tauri `src-tauri/src/sidecar.rs` | **锁死**：后端模块 100% 统一归口在 `backend/app/`（`backend/app/services/cloud_sync.py` 与 `backend/app/routers/admin.py`）；复用 `127.0.0.1` + `ALLOWED_ORIGINS_REGEX` + `X-Local-Token`（`hmac.compare_digest`）防 CSRF；`AdminTokenStore` 弃用 `keyring`，复用 `paths.py` 应用数据目录与阶段二受限加密存储工具（`0600` / Windows DPAPI）。**核对**：确认 `main.py` 路由注册顺序与阶段二加密工具导入路径。 | FastAPI 对 `*` CORS 开放、`X-Local-Token` 未覆盖管理写路由，或仍引入 `keyring` / 在 `backend/app/` 外建散落模块。 |
| **3. 前端适配器契约与壳层槽位** | `site/app/src/adapters/localApiAdapter.js`、`cloudPlaceholderAdapter.js`、`DashboardContent.jsx`、`Observatory.jsx`、`ChipsPanel.jsx`、`DesktopShell.jsx`（含 `extraNavSlot` Prop）、`CloudShell.jsx`、`main.cloud.jsx` | **锁死**：`supabaseCloudAdapter.js` 1:1 实现阶段一冻结的 `ObservatoryAdapter` 契约（`getMeta()`、`queryBasket()`、`listIssuers()`、`getSelection()`、`getTradesPage()`），并在 `main.cloud.jsx` 中直接替换 `cloudPlaceholderAdapter.js`；管理员第 5 项导航仅在 `status === 'UNLOCKED'` 时通过 `DesktopShell` 预留的 `extraNavSlot` Prop 动态挂载。**重基线 30%**：核对 `extraNavSlot` 样式与 `SettingsPage.jsx` 底部卡片及双层公共设施同步卡挂载点。 | 看板组件内硬编码直连本地 FastAPI URL、未替换 `cloudPlaceholderAdapter.js`，或绕过 `extraNavSlot` 硬改 `DesktopShell` 主导航。 |
| **4. 桌面打包公钥注入与兜底日历** | `src-tauri/tauri.conf.json`、`backend/bond_observatory_sidecar.spec`、`backend/resources/calendar_fallback.json` | **锁死**：仅允许编译期注入公开 `SUPABASE_URL` 与只读 `SUPABASE_ANON_KEY`，免 `.env` 启动；断网自动回退内置 `calendar_fallback.json`（覆盖至 `2027-12-31`）。 | 桌面安装包仍依赖外部 `.env` 或混入 `service_role` / 明文口令。 |

---

## 1. HTML 线稿参考置信度边界（T1 / T2 / T3 / T4）

对应交互线稿 `2026-12-06-ui-wireframe-v3.html` 的 **设置页底部管理员解锁卡（`#page-settings`）**、**云端公开版无侧栏顶栏（`#cloud-header`）**、**独立管理员控制台（`#page-admin`）** 与 **云端 Diff 确认抽屉（`#cloud-diff-drawer`）**：

| 置信度等级 | 对应线稿 | 工程约束定义 | 本阶段具体落点 |
| :--- | :---: | :--- | :--- |
| **T1 · 强约束（Must Match）** | `L1` | 红线级 UI/交互与隔离契约，必须 100% 满足，不得妥协。 | 1. **云端版物理无侧栏（`#cloud-header`）**：通过 `main.cloud.jsx` + `CloudShell` 构建，顶部仅保留品牌标识、“云端公开只读版”标签、精选池概览与双皮肤切换器，**彻底无左侧栏、无导入/浏览/设置/管理员入口**，双皮肤（`claude-paper` / `codex-crisp`）与桌面端 100% 一致。<br>2. **桌面端权限解耦**：未解锁时普通端零管理员菜单与云端标签；设置页最底部仅留克制的“管理员解锁”口令卡（免 `.env`）；仅当鉴权状态 `status === 'UNLOCKED'` 时，通过 `DesktopShell` 预留的 `extraNavSlot` Prop 动态挂载第 5 项「云端发布控制台」及剩余有效天数徽章，支持随时“退出管理员”。<br>3. **管理员控制台必备透视**：展示云端精选券数、覆盖发行人数、对照 Supabase Free **500 MB** 额度的空间占用与增量预估，以及 **剩余期限分布**（1年以内 / 1–3年 / 3–5年 / 5年以上）与 **含权与市场分布**（不含权普通 / 永续 `+N` / 可回售赎回 / 银行间 vs 交易所）。<br>4. **Diff 确认抽屉（`#cloud-diff-drawer`）**：明确区分“新增上传 / 增量补推 / 本地-云端差异（本地已删券）/ 公共基础设施更新”四类条目；**本地删券必须作为正常“数据差异”展示，绝不报错阻断**，由管理员自主勾选是否同步下架。 |
| **T2 · 弹性布局（Flexible）** | `L2` | 信息维度与操作能力必须齐全，表格列宽、筛选排布与抽屉样式复用阶段一组件库微调。 | 1. 云端精选券池浏览器（搜索、按期限/含权/同步状态筛选、目标展示区间设定、“+ 从本地库加入”、“移出所选”、“按均衡规则初始化 ~100 只示意”）。<br>2. 设置页与导入页的公共基础设施双层同步入口及同步水位展示：主操作「从云端同步日历与基准曲线」（`POST /api/public-infra/sync`，同步全部 3 张公共表）与次操作「从官网更新中债曲线」（阶段二 `POST /api/import/curves/sync`）。 |
| **T3 · 占位示意（Mock）** | `L3` | 仅作视觉示意，严禁硬编码或作为验收标准。 | 线稿演示数字（`100 只` / `26 家` / `38 / 500 MB` / `+12 / -3` / `6d` / 演示百分比）与演示债券行。 |
| **T4 · 严禁照搬（Prohibited）** | 无 | 线稿原型脚手架，生产代码必须 0 残留。 | 1. 顶部 `.sim-bar` 模式模拟器；<br>2. `.tier` / `.tier-legend` / `#tier-toggle`；<br>3. Diff 按钮的 `alert(...)` 假反馈；<br>4. 仅切换 `hidden` 类的假 `unlockAdmin()`（生产必须走 Edge Function 真实验签 + 独立入口编译裁剪）。 |

---

## 2. 冻结红线（Frozen Invariants）

以下 9 条为阶段三不可妥协的架构硬边界，**100% 对齐 Spec v2.3 与阶段一/二基准**：

1. **云端与本地严格 9 张独立业务表一致**：
   - 以阶段一 `backend/app/db/schema.sql` 为单一真源做 Postgres 方言镜像，Supabase Postgres 与本地 SQLite 严格保持同一套 9 张表名、列语义、可空性、CHECK 约束、主键与复合索引：**① `bonds`、② `dm_trades`、③ `dm_valuations`、④ `wind_interbank_daily`（保留 `fetch_status` `'OK'|'NO_TRADE'` 三态与空值 CHECK 约束）、⑤ `dm_exchange_daily`、⑥ `historical_outstanding`（保留 `is_approx` `0|1` 标记）、⑦ `market_calendar`（公共基础设施表，严格对齐 Plan 1 表名）、⑧ `curve_registry`（公共基础设施表）、⑨ `benchmark_curves`（公共基础设施表）**；本地 3 张运行表（`schema_meta`、`import_plans`、`import_plan_items`）绝不上云。
   - 9 张公开业务表全部启用 **RLS**：对 `anon` 角色**仅开放 `SELECT` 只读**，拒绝一切 `INSERT/UPDATE/DELETE`；另设公开只读 `cloud_meta`（存放全局递增 `sync_version` 与发布摘要）及**对 `anon` 零权限的私有表** `admin_config`、`admin_rate_limits`（仅 `service_role` 可读写）。
2. **普通桌面端仅只读同步公共基础设施表，绝不碰云端债券池**：
   - 未解锁管理员时，所有桌面端（含纯 DM 环境）提供清晰的两层公共设施同步：**主操作「从云端同步日历与基准曲线」**（`POST /api/public-infra/sync`，建库首次拉取 + 按需增量同步 `market_calendar`、`curve_registry`、`benchmark_curves` 全部 3 张公共表）与**次操作「从官网更新中债曲线」**（阶段二 `POST /api/import/curves/sync`，直连中债官网公开 HTTP，不依赖 Wind 也不依赖云端，亦供管理员拉新后推云）；断网或超时时静默平滑回退至内置 `calendar_fallback.json`（覆盖至 `2027-12-31`），绝不弹窗报错，且绝不访问云端 6 张债券业务表。
3. **同包免 `.env`（仅内置公开 URL + 只读 `anon key`）**：
   - 普通同事与管理员使用完全相同的 `.exe` / `.dmg` 安装包，零外部 `.env` 依赖；编译期仅内置公开 `SUPABASE_URL` 与只读 `SUPABASE_ANON_KEY`，**严禁出现 `service_role key`、管理员明文口令或可写数据库直连串**。
4. **Edge Function 加盐哈希口令 + IP/全局防爆破限流 + 7 天凭证每日/启动/写前复验（改密即失效）**：
   - 口令在 `admin-sync` Edge Function 服务端执行加盐慢哈希（PBKDF2-SHA256 / scrypt）常量时间比对；同时实施 **单 IP 限流**（如 15 分钟内失败 5 次锁定）与 **全局失败次数限流**（如 15 分钟内全局失败 20 次触发冷却），超限返回 `429 Too Many Requests`。
   - 校验通过签发 **7 天有效** HMAC-SHA256 签名凭证，Payload 绑定 `passcode_version`，落盘至 `backend/app/paths.py` 应用数据目录下的系统受限加密文件（macOS/Linux `0600` 权限、Windows 原生 DPAPI，弃用 `keyring`）；桌面端在 **① 启动时、② 每日定时、③ 每次云端写操作前** 强制调用 `check` 复验。一旦 Supabase 后台修改口令（触发器自动递增 `passcode_version`），旧凭证立即返回 `401`，桌面端自动销毁本地凭证并隐藏管理员控制台。
5. **本地 FastAPI 锁 `Origin` + 随机 `X-Local-Token` 防 CSRF**：
   - 复用 Plan 1 Task 1.3 的 `LocalSecurityMiddleware`：FastAPI 仅监听 `127.0.0.1`，严格校验 `Origin` 匹配 `ALLOWED_ORIGINS_REGEX` 且 `X-Local-Token` 匹配 Tauri 启动期注入的高熵随机令牌（`hmac.compare_digest`），所有 `/api/admin/*` 与 `/api/public-infra/sync` 路由均受保护，非法跨站请求一律返回 `403`。
6. **云端 100 只示意起步（可扩至 500～800 只）**：
   - 初期以 ~100 只均衡抽选的代表性信用债 + 公共基础设施表跑通全链路，控制台对照 Supabase Free **500 MB** 限额实时测算当前占用与本次增量，架构与查询性能平滑支撑后续扩展至 500～800 只。
7. **Supabase RPC 破 1,000 行截断 + GitHub Actions 3 天保活 + 前端 IndexedDB + `sync_version` 缓存**：
   - 单券全周期走势与单券/多券分组筹码分桶走 Postgres 只读聚合 RPC（`get_bond_series_bundle`、`get_chips_distribution(p_bond_codes TEXT[], ...)`）在数据库内批量聚合返回，彻底规避 PostgREST 默认 1,000 行截断；逐笔明细展开时显式分页拉取。
   - `.github/workflows/supabase-keepalive.yml` 每 3 天执行一次只读探测防止 Supabase Free 7 天休眠。
   - 云端前端启动先查 `get_cloud_meta().sync_version`，按 `(resource_key, sync_version)` 缓存目录与单券聚合结果至 IndexedDB；二次访问零单券 RPC 流量，`sync_version` 递增后旧缓存自动失效。
8. **本地删券差异在 Diff 页作正常“数据差异”展示绝不报错**：
   - 云端在架但本地已删除的券，由 `compute_cloud_diff` 归类为正常的 `LOCAL_DELETED_DIFF`（本地/云端数据差异），标注释放空间并交由管理员自主勾选是否同步从云端清理，绝不抛错或阻断其余条目发布。
9. **云端 `main.cloud.jsx` 物理隔离零残留**：
   - `BUILD_TARGET=cloud vite build` 仅从 `index.cloud.html` / `main.cloud.jsx` 构建 `dist-cloud/`，编译期物理裁剪所有桌面模块，产物中零侧栏、零导入向导、零数据集浏览器、零设置页、零管理员控制台、零 Tauri IPC、零 `localApiAdapter`。

---

## 3. 任务依赖 DAG 与逐任务准施工细纲（Task 3.1 ～ Task 3.6）

### 3.1 任务依赖 DAG 与并行波次

| 任务编号 | 任务名称 | 定位标注 | 前置依赖 | 并行波次 | 对应 Spec 目标 |
| :---: | :--- | :---: | :---: | :---: | :--- |
| **Task 3.1** | Supabase 9 张公开只读表 DDL + RLS + 私有 `admin_config` + 只读聚合 RPC | `准施工级` | 无（过 §0 闸门） | **Wave 1** | `G5(R5.1/R5.2)`, `G6(R6.1)`, `R2.2` |
| **Task 3.2** | Supabase Edge Function `admin-sync`（哈希验密/防爆破/`check`/`status`/`sync`） | `准施工级` | `3.1` | **Wave 2**（可与 `3.4` 并行） | `G5(R5.2)`, `G6(R6.2)` |
| **Task 3.3** | 本地云端同步引擎、公共基础设施同步与 FastAPI `/api/admin/*` + `/api/public-infra/sync` | `准施工级` | `3.1`, `3.2` | **Wave 3**（可与 `3.4` 并行） | `G5(R5.1/R5.2)`, `G6(R6.2)` |
| **Task 3.4** | 云端只读适配器 `supabaseCloudAdapter.js`（RPC + 分页 + IndexedDB 缓存）与 `main.cloud.jsx` 接入 | `准施工级` | `3.1` | **Wave 2**（与 `3.2` / `3.3` 并行） | `G6(R6.1)`, `R1.2`, `R2.2` |
| **Task 3.5** | 设置页管理员解锁卡与独立管理员控制台 UI（动态挂载至 `DesktopShell` 管理员槽位） | `弹性接缝` | `3.3` | **Wave 4** | `G5(R5.1/R5.2)`, `G6(R6.2)` |
| **Task 3.6** | Cloudflare Pages 100 只示意池部署 + GitHub Actions 3 天保活 + 免 `.env` 打包验证与收官验收 | `准施工级` | `3.4`, `3.5` | **Wave 5**（最终收官） | Spec §4 阶段三标志 1～3 |

- **关键路径**：`3.1 → 3.2 → 3.3 → 3.5 → 3.6`；**前端并行支路**：`3.1` 完成后立即并行启动 `3.4`（云端只读适配器与 `main.cloud.jsx` 联调），在 `3.6` 与桌面管理端汇合验收。

---

### Task 3.1 · Supabase 9 张公开只读表 DDL + RLS + 私有 `admin_config` + 只读聚合 RPC

- **定位**：`准施工级` ｜ **前置依赖**：无（通过 §0 Re-baseline 闸门）
- **对应 Spec**：`G5(R5.1, R5.2)`、`G6(R6.1)`、`G2(R2.2)`、Spec §2.3 核心数据口径红线

#### 1. 精确文件与核心对象签名
- **新建文件**：`supabase/migrations/001_init.sql`
- **9 张公开只读业务表（以阶段一 `backend/app/db/schema.sql` 为单一真源做 Postgres 方言镜像，确保表名、列名、可空性、CHECK 约束、主键与复合索引 100% 一致，仅做 SQLite → Postgres 类型与语法方言转换）**：
  - `bonds(bond_code PK, short_name, issuer, market CHECK('IB','SH','SZ','BJ'), category, bond_type, issue_method CHECK('公募','私募'), issue_date, interest_start, maturity_date, first_exercise_date, issue_size_wan, term_structure, callable_flag, perpetual_flag, cashflow_flag, historical_terms_json, waves_json, extra_json, updated_at)`
  - `dm_trades(dedup_hash PK, bond_code FK ON DELETE CASCADE, trade_date, trade_time, channel, clean_price, ytm_pct, yte_pct, display_yield_pct, yield_basis CHECK('YTM','YTE','RAW'), tenor_years, tenor_source, volume_wan, seq_in_bucket, price_flag, source_json, imported_at)`
  - `dm_valuations(bond_code FK, trade_date, PK(bond_code, trade_date), clean_price, ytm_pct, yte_pct, tenor_years, tenor_source, valuation_source DEFAULT 'DM中债估值', source_json, imported_at)`
  - `wind_interbank_daily(bond_code FK, trade_date, PK(bond_code, trade_date), fetch_status CHECK('OK','NO_TRADE'), avg_clean_price, face_volume_wan, amount_wan, source_label DEFAULT 'Wind Excel', source_json, imported_at)` + `CHECK((fetch_status='NO_TRADE' AND avg_clean_price IS NULL AND face_volume_wan IS NULL AND amount_wan IS NULL) OR fetch_status='OK')`
  - `dm_exchange_daily(bond_code FK, trade_date, PK(bond_code, trade_date), avg_clean_price, face_volume_wan, amount_wan, trade_count, source_label DEFAULT 'DM交易所日聚合', source_json, imported_at)`
  - `historical_outstanding(bond_code FK, trade_date, PK(bond_code, trade_date), outstanding_wan, is_approx CHECK(0,1), source_label, imported_at)`
  - `market_calendar(market CHECK('IB','SH','SZ','BJ'), trade_date, PK(market, trade_date), is_open CHECK(0,1), source DEFAULT 'supabase')`
  - `curve_registry(curve_id PK, family UNIQUE, curve_type, tenors_json, coverage_end, updated_at)`
  - `benchmark_curves(curve_id FK ON DELETE CASCADE, trade_date, tenor_years, PK(curve_id, trade_date, tenor_years), yield_pct, source_json)`
  - 复合索引与 Plan 1 Task 1.1 一一对应（`idx_bonds_issuer_market`、`idx_dm_trades_bond_date`、`idx_wind_ib_date_status` 等）。
- **元数据与私有鉴权/限流表**：
  - `cloud_meta(id INT PRIMARY KEY CHECK(id=1), sync_version BIGINT NOT NULL DEFAULT 1, published_bond_count INT NOT NULL DEFAULT 0, db_size_bytes BIGINT NOT NULL DEFAULT 0, updated_at TIMESTAMPTZ NOT NULL DEFAULT now())`（RLS：`anon` 仅 `SELECT`）。
  - `admin_config(id INT PRIMARY KEY CHECK(id=1), passcode_hash TEXT NOT NULL, passcode_salt TEXT NOT NULL, passcode_version INT NOT NULL DEFAULT 1, updated_at TIMESTAMPTZ NOT NULL DEFAULT now())`（RLS：开启且**不授予 `anon`/`authenticated` 任何策略**，仅 `service_role` 可访问）+ 触发器 `trg_bump_passcode_version`（`BEFORE UPDATE OF passcode_hash, passcode_salt` 自动执行 `NEW.passcode_version := OLD.passcode_version + 1; NEW.updated_at := now();`）。
  - `admin_rate_limits(scope_key TEXT PRIMARY KEY, fail_count INT NOT NULL DEFAULT 0, window_start TIMESTAMPTZ NOT NULL, locked_until TIMESTAMPTZ)`（RLS：同上，仅 `service_role` 可读写；`scope_key` 支持 `ip:<addr>` 与 `global` 双维度）。
- **只读聚合 RPC 函数（`SECURITY INVOKER` + `STABLE`，仅授予 `anon` `EXECUTE`）**：
  - `get_cloud_meta() RETURNS JSONB`：返回 `{ sync_version, published_bond_count, db_size_bytes, calendar_bounds, curve_families, catalog_summary, updated_at }`（含轻量精选券目录，供前端一次拉取）。
  - `get_bond_series_bundle(p_bond_codes TEXT[], p_start_date TEXT, p_end_date TEXT) RETURNS JSONB`：数据库内聚合拼装选定债券的 `observations`（估值）、`quantities`（按市场路由 `wind_interbank_daily` / `dm_exchange_daily` + `historical_outstanding`）、`curveNodes`、`curveTenors`、`calendar`、`closedCalendar` 与 `coverageAlerts`（`NO_TRADE` 不告警），单次 JSONB 返回彻底绕过 PostgREST 1,000 行截断。
  - `get_chips_distribution(p_bond_codes TEXT[], p_start_date TEXT, p_end_date TEXT, p_bucket_count INT DEFAULT 40) RETURNS JSONB`：批量入参 `p_bond_codes TEXT[]`，在数据库内按价格/收益率区间对单只或多只分组债券的 `dm_trades` 与存量加权分桶一次聚合返回，直接支持 `ChipsPanel.jsx` 的单券与多券分组视图，零原始逐笔传输。
  - `get_admin_db_footprint() RETURNS JSONB`（仅授予 `service_role`）：调用 `pg_database_size(current_database())` 与 9 表 `pg_total_relation_size` / 行数统计，支撑 500 MB 容量看板。

#### 2. 简明 TDD 核心用例清单（Red → Verify）
- **测试文件**：`tests/cloud/test_supabase_schema_rpc.py`（针对本地 Supabase Postgres / `supabase db reset` 实例）
- **核心 Red 用例**：
  1. `test_9_business_tables_exact_column_parity_with_sqlite()`：以阶段一 `backend/app/db/schema.sql` 为单一真源，比对 Postgres `information_schema.columns`（表名、列名、可空性 `is_nullable`）、主键、CHECK 约束与复合索引与 SQLite 9 张表 100% 一致；验证 `wind_interbank_daily` 写入 `NO_TRADE` + 非空价格触发 `CheckViolation`。
  2. `test_rls_anon_readonly_and_private_tables_denied()`：以 `anon` 角色对 9 表执行 `SELECT` 成功、对任意表执行 `INSERT/UPDATE/DELETE` 全部被 RLS 拦截；查询 `admin_config` 与 `admin_rate_limits` 返回权限拒绝或 0 行。
  3. `test_admin_config_trigger_bumps_passcode_version()`：以 `service_role` 更新 `admin_config.passcode_hash`，断言 `passcode_version` 自动从 `1` 递增至 `2`。
  4. `test_rpc_series_bundle_breaks_1000_row_limit()`：向单只测试券写入 `1,500` 个交易日 `dm_valuations` 与 `dm_exchange_daily`，以 `anon` 调用 `get_bond_series_bundle`，断言返回点数 `== 1500`（未被 1,000 行截断）且 `coverageAlerts` 语义与本地一致。
  5. `test_rpc_chips_distribution_aggregates_buckets()`：向两只测试券写入 `2,500` 笔 `dm_trades`，分别以单券 `p_bond_codes=['B1']` 与多券分组 `p_bond_codes=['B1','B2']` 调用 `get_chips_distribution(p_bond_codes, ..., 40)`，断言一次聚合返回全部目标分桶（每组桶数 `<= 40`）且总成交量守恒（误差 `< 1e-6`）。
- **Verify 命令**：
  ```bash
  supabase db reset
  pytest tests/cloud/test_supabase_schema_rpc.py -v
  ```

#### 3. 验收标准表（定性 + 定量）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 云端 9 张业务表以阶段一 `backend/app/db/schema.sql` 为单一真源做 Postgres 方言镜像，严格同构无混表；`anon` 角色绝对只读且无法触碰管理员私有配置；改密自动推进口令版本号；单券全周期走势与单券/多券分组筹码在数据库内部批量聚合返回，彻底突破 1,000 行限制。 | 1. 9 张业务表的表名、列名、可空性、CHECK 约束、主键与复合索引与 `backend/app/db/schema.sql` 一致率 = `100%`，`wind_interbank_daily` `NO_TRADE` 脏数据拦截率 = `100%`；<br>2. `anon` 对 9 表写操作拒写率 = `100%`，对 `admin_config`/`admin_rate_limits` 读拦截率 = `100%`；<br>3. 更新 `passcode_hash` 后 `passcode_version` 递增增量 `== 1`；<br>4. 1,500 日单券经 `get_bond_series_bundle` 返回行数 `== 1500`（截断数 = `0`）；2,500 笔成交经 `get_chips_distribution(p_bond_codes TEXT[], ...)` 单券与多券分组一次聚合返回桶数 `<= 40` 且量能误差 `< 1e-6`。 |

---

### Task 3.2 · Supabase Edge Function `admin-sync`

- **定位**：`准施工级` ｜ **前置依赖**：`Task 3.1`
- **对应 Spec**：`G5(R5.2)`、`G6(R6.2)`

#### 1. 精确文件与核心动作签名
- **新建文件**：
  - `supabase/functions/admin-sync/index.ts`（主路由入口）
  - `supabase/functions/admin-sync/auth.ts`（PBKDF2-SHA256 常量时间比对、HMAC-SHA256 7 天 Token 签发/验签、IP+全局双维度防爆破限流）
  - `supabase/functions/admin-sync/sync_tx.ts`（9 表分批幂等 Upsert、下架券级联删除、递增 `cloud_meta.sync_version`）
- **统一端点契约**（`POST /functions/v1/admin-sync`，JSON body `{ action, ... }`，内部使用环境变量 `SUPABASE_SERVICE_ROLE_KEY` 与 `ADMIN_TOKEN_SIGNING_SECRET`）：
  1. `action: "verify"`（登录解锁）：
     - 入参：`{ action: "verify", passcode: string }`；
     - 逻辑：提取客户端 IP → 查询 `admin_rate_limits` 校验 `ip:<addr>`（15m 内 `>=5` 次失败锁 15m）与 `global`（15m 内 `>=20` 次失败锁 15m），命中直接返 `429 { error: "rate_limited", retry_after_sec }` → 读 `admin_config` 执行 PBKDF2-SHA256 + `timingSafeEqual` 比对 → 失败递增双计数返 `401`；成功清零单 IP 计数并签发 7 天 Token（Payload：`{ sub: "admin", pv: passcode_version, iat, exp: iat + 7*86400 }`），返回 `200 { token, expires_at, passcode_version }`。
  2. `action: "check"`（启动/每日/写前复验）：
     - 入参：Header `X-Admin-Token: <token>` + `{ action: "check" }`；
     - 逻辑：验证 HMAC 签名与 `exp` 未过期 → 实时查 `admin_config.passcode_version` 核对 `payload.pv === current_pv`；不匹配或过期返 `401 { error: "token_invalidated" }`，通过返 `200 { valid: true, expires_at, remaining_days }`。
  3. `action: "status"`（云端券池与容量摘要）：
     - 入口强制执行 `check`；返回云端全部在架券覆盖摘要（`bond_code`、`min_date`、`max_date`、`row_counts`）、3 张公共表最新日期水位、`cloud_meta.sync_version` 与 `get_admin_db_footprint()`（当前占用 MB / 500 MB）。
  4. `action: "sync"`（事务增量写入与可选下架）：
     - 入口强制执行 `check`（写前复验）；
     - 入参：`{ action: "sync", upsert_batches: { bonds?, dm_valuations?, dm_trades?, wind_interbank_daily?, dm_exchange_daily?, historical_outstanding?, market_calendar?, curve_registry?, benchmark_curves? }, delete_bond_codes?: string[], commit_version?: boolean }`；
     - 逻辑：按父子外键顺序分批 `ON CONFLICT DO UPDATE` 幂等写入 9 表 → 若有 `delete_bond_codes` 执行 `DELETE FROM bonds WHERE bond_code = ANY(...)`（级联清理子表）→ 末批 `commit_version: true` 时原子递增 `cloud_meta.sync_version` 并刷新 `published_bond_count` 与 `db_size_bytes`，返回 `200 { sync_version, written_counts, deleted_bonds, db_size_bytes }`。

#### 2. 简明 TDD 核心用例清单（Red → Verify）
- **测试文件**：`supabase/functions/admin-sync/admin_sync_test.ts`（`deno test`）
- **核心 Red 用例**：
  1. `test_verify_wrong_passcode_triggers_ip_and_global_rate_limit()`：同 IP 连续 5 次错口令后第 6 次返 `429`；更换不同 IP 累计全局 20 次失败后新 IP 亦返 `429`。
  2. `test_verify_success_issues_7day_token_and_check_passes()`：正确口令返 `200` 且 `exp - iat == 604800`；携带该 Token 调 `check` 返 `200 { valid: true }`。
  3. `test_passcode_rotation_immediately_invalidates_existing_token()`：在 DB 更新 `admin_config.passcode_hash`（`passcode_version` 变为 `2`）后，用旧 Token 调 `check` 与 `sync` 均立即返 `401`。
  4. `test_sync_idempotent_upsert_delete_and_bumps_sync_version()`：发送 2 次相同批次的 `sync` 请求（含 1 只删除券 + `commit_version: true`），断言无重复行、指定券已级联删除、`cloud_meta.sync_version` 原子递增。
  5. `test_sync_rejects_unauthenticated_or_tampered_token()`：缺 Token 或篡改 Payload 调 `status`/`sync` 均返 `401`，数据库 0 变更。
- **Verify 命令**：
  ```bash
  deno test --allow-env --allow-net supabase/functions/admin-sync/admin_sync_test.ts
  ```

#### 3. 验收标准表（定性 + 定量）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 管理员口令仅在服务端加盐慢哈希校验，同时抵御单点与分布式暴力破解；签发 7 天凭证在后台改密后立即失效；云端写入强鉴权、幂等且原子递增全局版本号。 | 1. 单 IP 失败第 `6` 次及全局失败第 `21` 次返回 HTTP `429`（拦截率 100%）；<br>2. 签发 Token 有效期严格等于 `604,800s`（7 天）；<br>3. 修改 `admin_config` 后旧 Token 复验/写入返回 `401` 耗时 `< 1` 次请求（即时失效）；<br>4. 重复推送同批数据后 9 表重复行数 = `0`，末批提交后 `sync_version` 增量 `== 1`。 |

---

### Task 3.3 · 本地云端同步引擎、公共基础设施同步与 FastAPI 路由

- **定位**：`准施工级` ｜ **前置依赖**：`Task 3.1`、`Task 3.2`
- **对应 Spec**：`G5(R5.1, R5.2)`、`G6(R6.2)`

#### 1. 精确文件与核心类/函数/路由签名
- **新建文件（与阶段一、二 100% 统一在 `backend/app/` 下）**：
  - `backend/app/services/cloud_sync.py`（核心服务与算法）
  - `backend/app/routers/admin.py`（注册至 `backend/app/main.py`，自动受 `LocalSecurityMiddleware` 的 `Origin` + `X-Local-Token` 保护）
- **核心类与函数签名（`backend/app/services/cloud_sync.py`）**：
  - `class AdminTokenStore`：
    - `save(token: str, expires_at: str, last_checked_at: str) -> None`、`load() -> AdminSession | None`、`clear() -> None`、`needs_daily_recheck(now: datetime) -> bool`。
    - **弃用 `keyring`**：移除所有 `keyring` 依赖，改为复用阶段一 `backend/app/paths.py` 应用数据目录下的系统受限加密文件（macOS/Linux `0600` 权限、Windows 系统原生 DPAPI 加密），与阶段二 DM 凭证共用同一底层加密存储工具，严禁存明文口令。
  - `def sync_public_infra(db_path: Path, supabase_url: str, anon_key: str, fallback_calendar_path: Path, timeout_sec: float = 8.0) -> PublicInfraSyncResult`：
    - 支撑**主操作「从云端同步日历与基准曲线」**（`POST /api/public-infra/sync`，所有含纯 DM 桌面端均可用）：仅用公开 `SUPABASE_URL` + 只读 `anon key` 同步 `market_calendar`、`curve_registry`、`benchmark_curves` 全部 3 张公共表（绝不查询 6 张债券业务表），按水位 `INSERT OR REPLACE` 入本地库；网络异常/超时时静默捕获并确保 `calendar_fallback.json` 已加载，返回 `{ source: "supabase" | "bundled_fallback", calendar_end, curve_count, updated_rows }`。
    - **双层同步分工**：本路由与阶段二已有次操作**「从官网更新中债曲线」**（`POST /api/import/curves/sync`，直连中债官网公开 HTTP、不依赖 Wind 也不依赖云端，仅更新曲线表，亦供管理员拉新后推云）并存互补、职责清晰解耦。
  - `def select_balanced_subset(conn: sqlite3.Connection, target_count: int = 100, max_per_issuer: int = 4) -> list[str]`：
    - 按均衡规则从本地库初选代表性券池（默认 ~100 只，参数可调至 500～800）：限制单发行人上限，分层覆盖 4 个剩余期限档位（`<1Y`、`1–3Y`、`3–5Y`、`>5Y`），兼顾银行间/交易所与不含权/永续/含权结构，同层按活跃度优先。
  - `def compute_cloud_diff(conn: sqlite3.Connection, selected_codes: list[str], date_start: str, date_end: str, cloud_status: dict) -> CloudDiffResult`：
    - **一级预检**：检查 `selected_codes` 在本地是否覆盖 `[date_start, date_end]`，生成非阻断 `local_coverage_warnings`。
    - **二级 Diff 分类**（四类清晰分离）：
      1. `add_bonds`: 本地入选且云端未上架的券（附预估增量字节数）；
      2. `incremental_append`: 云端已在架且本地有新交易日数据的券；
      3. `local_deleted_diff`: **云端在架但本地 `bonds` 表已不存在的券**（**正常数据差异，绝不抛错**，附云端当前行数与可释放字节数，`default_selected: False` 由管理员自主勾选）；
      4. `public_infra_updates`: `market_calendar` / `curve_registry` / `benchmark_curves` 本地新于云端的增量行。
  - `def execute_cloud_sync(conn: sqlite3.Connection, token_store: AdminTokenStore, diff_decision: DiffDecision, batch_size: int = 500) -> SyncExecutionResult`：
    - 写前强制调 Edge Function `check` 复验（若 `401` 立即 `token_store.clear()` 并上抛 `AdminSessionExpiredError`）；按决策分批推送 `upsert_batches` 与管理员勾选的 `delete_bond_codes`，末批带 `commit_version: true`。
- **FastAPI 路由（`backend/app/routers/admin.py`，全部经 `LocalSecurityMiddleware` 防 CSRF）**：
  - `POST /api/public-infra/sync`（主操作「从云端同步日历与基准曲线」，同步全部 3 张公共表；所有含纯 DM 桌面端均可用，无需管理员解锁；与阶段二次操作 `POST /api/import/curves/sync` 互补）
  - `POST /api/admin/auth/unlock` / `POST /api/admin/auth/check` / `POST /api/admin/auth/lock`
  - `GET /api/admin/pool/overview`（未解锁返 `401`；返回云端券池、4 档期限分布、含权/市场分布与 500 MB 容量预估）
  - `POST /api/admin/pool/auto-select`（调 `select_balanced_subset`）
  - `POST /api/admin/sync/diff`（调 `compute_cloud_diff`）
  - `POST /api/admin/sync/execute`（调 `execute_cloud_sync`）

#### 2. 简明 TDD 核心用例清单（Red → Verify）
- **测试文件**：`tests/backend/test_cloud_sync.py`、`tests/backend/test_api_admin.py`
- **核心 Red 用例**：
  1. `test_public_infra_sync_online_and_offline_fallback(tmp_path)`：在线 mock 仅请求 `market_calendar`/`curve_registry`/`benchmark_curves`（断言 0 次请求 6 张债券表）并写入本地；模拟 `TimeoutError` 时静默回退 `calendar_fallback.json`，返回 `source == "bundled_fallback"` 且零未捕获异常。
  2. `test_select_balanced_subset_respects_issuer_cap_and_strata()`：在 500 只合成多发行人库上调用 `select_balanced_subset(conn, target_count=100, max_per_issuer=4)`，断言返回长度 `== 100`、任意单发行人占比 `<= 4` 只、4 个期限档位与 IB/SH/SZ 均有覆盖。
  3. `test_compute_cloud_diff_classifies_local_deleted_as_normal_diff()`：本地删除已在云端的 `102682614.IB` 后调用 `compute_cloud_diff`，断言**零异常抛出**、该券进入 `local_deleted_diff` 且标注可释放字节数，其余新增/增量券正常分类。
  4. `test_admin_token_store_uses_paths_restricted_encrypted_file_without_keyring(tmp_path)`：校验 `AdminTokenStore` 写入 `backend/app/paths.py` 应用数据目录下的受限加密文件（POSIX 下文件权限 `0o600`、Windows 走原生 DPAPI），与阶段二 DM 凭证共用同一底层存储工具，代码零 `keyring` 导入且落盘内容不含明文口令。
  5. `test_execute_sync_rechecks_token_and_clears_on_401()`：模拟写前 `check` 返回 `401`，断言 `execute_cloud_sync` 抛出 `AdminSessionExpiredError`、`AdminTokenStore.load() is None` 且未发起 `action: "sync"` 写入请求。
  6. `test_admin_routes_enforce_csrf_and_unlock_guard()`：外部 `Origin` 或缺 `X-Local-Token` 调用 `/api/admin/sync/diff` 返 `403`；有合法本地 Token 但未解锁管理员时调用 `/api/admin/pool/overview` 返 `401`。
- **Verify 命令**：
  ```bash
  pytest tests/backend/test_cloud_sync.py tests/backend/test_api_admin.py -v
  ```

#### 3. 验收标准表（定性 + 定量）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 后端模块 100% 统一在 `backend/app/` 下；`AdminTokenStore` 弃用 `keyring` 并复用阶段一/二受限加密文件托管；普通桌面端通过主操作免配置同步全部 3 张公共表（与阶段二官网曲线次操作分工清晰），断网平滑兜底且零触碰云端债券池；均衡初选兼顾发行人、期限与含权多样性；本地删券在 Diff 引擎中作为正常数据差异分类不报错；管理路由受 CSRF 与写前复验双重护航。 | 1. `backend/app/services/cloud_sync.py` 与 `backend/app/routers/admin.py` 路径一致率 = `100%`，`keyring` 依赖数 `== 0`，POSIX 凭证文件权限 `== 0600`（Windows 走 DPAPI）；<br>2. `sync_public_infra` 对 6 张债券业务表的 HTTP 请求数 `== 0`，断网未捕获异常数 `== 0`；<br>3. `select_balanced_subset(100, max_per_issuer=4)` 返回 `== 100` 只，单发行人最大券数 `<= 4`；<br>4. 本地删券进入 `local_deleted_diff` 正确率 = `100%`，抛错次数 `== 0`；<br>5. 外部 `Origin` / 缺 `X-Local-Token` 拦截率 = `100%`（HTTP `403`）；写前 `401` 时本地凭证清除率 = `100%` 且后续写请求数 `== 0`。 |

---

### Task 3.4 · 云端只读适配器 `supabaseCloudAdapter.js` 与 `main.cloud.jsx` 接入

- **定位**：`准施工级` ｜ **前置依赖**：`Task 3.1`（可与 `Task 3.2`、`Task 3.3` 并行）
- **对应 Spec**：`G6(R6.1)`、`G1(R1.2)`、`G2(R2.2)`

#### 1. 精确文件与核心接口签名
- **新建/修改文件**：
  - 新建 `site/app/src/adapters/cloudCacheDb.js`（轻量 IndexedDB 封装：`bo_cloud_cache_v1`）
  - 新建 `site/app/src/adapters/supabaseCloudAdapter.js`（只读 Supabase REST/RPC 客户端，仅读编译期公开 `VITE_SUPABASE_URL` 与 `VITE_SUPABASE_ANON_KEY`）
  - 修改 `site/app/src/main.cloud.jsx` 与 `site/app/src/shell/CloudShell.jsx`（**在 `main.cloud.jsx` 中直接以 `supabaseCloudAdapter.js` 替换阶段一预埋的 `cloudPlaceholderAdapter.js`**，完善 `#cloud-header` 精选池概览与只读标识）
- **1:1 实现阶段一已冻结的 `ObservatoryAdapter` 契约**：
  - `createSupabaseCloudAdapter({ supabaseUrl, anonKey, cacheDb })` 返回对象严格实现全部 5 个契约方法：
    - `getMeta()`：先请求轻量 `rpc/get_cloud_meta` 获取 `sync_version`；若 IndexedDB 中存储的 `sync_version` 与云端不一致则整库清空旧缓存并更新版本；命中则直接复用缓存目录，返回 `{ defaultIds, calendarBounds, curveFamilies, facets, syncVersion, publishedBondCount }`。
    - `queryBasket(params)`：在已缓存的轻量化精选目录（100～800 只）上按与 `localApiAdapter` 完全一致的筛选/排序/分页语义返回 `{ total, page, page_size, items, facets }`。
    - `listIssuers(q)`：从已缓存目录实时过滤返回发行人列表。
    - `getSelection({ ids, start, end, details })`：按 `(sortedIds, start, end, syncVersion)` 查 IndexedDB；命中直接零网络返回；未命中调用 `rpc/get_bond_series_bundle` 与（需筹码时）批量入参 `rpc/get_chips_distribution({ p_bond_codes: ids, ... })`（一次聚合支撑 `ChipsPanel.jsx` 单券与多券分组）并回填缓存；严格返回 `{ observations, quantities, curveNodes, curveTenors, calendar, closedCalendar, sourceRows, coverageAlerts }`。
    - `getTradesPage({ bondCode, start, end, page, pageSize })`：仅在用户展开“逐笔明细”时按 `Range` / `limit+offset` 分页查询 `dm_trades` 只读表，单页默认 100 条。
- **物理隔离硬约束**：`main.cloud.jsx` 替换完成后不再引用 `cloudPlaceholderAdapter.js`；`main.cloud.jsx` 与 `CloudShell.jsx` 严禁 import `DesktopShell`、`localApiAdapter`、任何 `pages/` 桌面页面或 `@tauri-apps/*`。

#### 2. 简明 TDD 核心用例清单（Red → Verify）
- **测试文件**：`site/app/tests/supabase-cloud-adapter.test.mjs`、`site/app/tests/build-isolation.test.mjs`（扩充）
- **核心 Red 用例**：
  1. `test_cloud_adapter_hits_indexeddb_on_second_visit()`：同 `sync_version=5` 连续两次调用 `getSelection({ ids:['148775.SZ'], start:'2025-01-01', end:'2026-06-30' })`，断言第 1 次 `fetch` 调 RPC 1 次，第 2 次 `fetch` 调用次数为 `0` 且返回数据一致。
  2. `test_cloud_adapter_invalidates_cache_when_sync_version_bumps()`：`get_cloud_meta` 返回 `sync_version=6` 后，旧版本缓存自动清空，重新触发单券 RPC 并写入新版本。
  3. `test_cloud_adapter_paginates_trades_on_demand()`：默认 `details:false` 时 0 次请求 `dm_trades`；调用 `getTradesPage({ bondCode, page:2, pageSize:100 })` 携带正确分页偏移与只读 `apikey` Header。
  4. `test_cloud_adapter_matches_observatory_contract_and_replaces_placeholder()`：断言 `supabaseCloudAdapter` 完整实现 `ObservatoryAdapter` 5 个方法（`getMeta`/`queryBasket`/`listIssuers`/`getSelection`/`getTradesPage`），且 `main.cloud.jsx` 已直接替换为 `supabaseCloudAdapter`（不再引用 `cloudPlaceholderAdapter`）。
  5. `test_dist_cloud_zero_desktop_or_admin_leakage()`：执行 `npm run build:cloud` 后扫描 `dist-cloud/`，断言零命中 `DesktopShell|localApiAdapter|cloudPlaceholderAdapter|数据集浏览器|云端发布控制台|admin-sync|@tauri-apps|X-Local-Token`。
- **Verify 命令**：
  ```bash
  cd site/app && npm test && npm run build:cloud
  ! grep -rnE "DesktopShell|localApiAdapter|cloudPlaceholderAdapter|数据集浏览器|云端发布控制台|admin-sync|@tauri-apps|X-Local-Token" dist-cloud/
  ```

#### 3. 验收标准表（定性 + 定量）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 云端公开版无缝复用阶段一全维度看板与双皮肤，无需复制业务视图代码；二次看券零流量秒开，管理员发版后自动失效刷新；`dist-cloud/` 产物物理隔离零桌面与管理员代码残留。 | 1. 相同 `sync_version` 二次调用 `getSelection` 触发单券 RPC 次数 `== 0`；<br>2. `sync_version` 递增后旧版缓存清理率 = `100%`；<br>3. `dist-cloud/` 对桌面/管理员/Tauri 关键字 `grep` 残留数 = `0`；<br>4. `<CloudShell />` `<aside>` 数量 `== 0`，双皮肤切换与桌面端 Token 一致率 = `100%`。 |

---

### Task 3.5 · 设置页管理员解锁卡与独立管理员控制台 UI

- **定位**：`弹性接缝（30% UI 接缝）` ｜ **前置依赖**：`Task 3.3`
- **对应 Spec**：`G5(R5.1, R5.2)`、`G6(R6.2)`
- **弹性说明**：组件拆分、表格样式、抽屉动效与筛选排布遵循线稿 T2 弹性复用阶段一组件库；下方列出的 T1 强约束、状态机与 `DesktopShell` 槽位契约不可妥协。

#### 1. 精确文件与核心挂载契约
- **新建/修改文件**：
  - 新建 `site/app/src/contexts/AdminSessionContext.jsx`（维护 `LOCKED | VERIFYING | UNLOCKED | REVALIDATING` 状态机；应用启动自动触发一次 `check`、运行期每 24h 定时复验、收到任意 `401` 自动清态并跳回 `分析看板`）
  - 接入阶段一 `site/app/src/shell/DesktopShell.jsx` 预留的 **`extraNavSlot` Prop**（在桌面应用根组件中消费 `AdminSessionContext`：**仅当 `status === 'UNLOCKED'` 时通过 `extraNavSlot` 动态挂载第 5 项「云端发布控制台」导航、剩余有效天数徽章与「退出管理员」按钮**；未解锁时传入 `extraNavSlot={null}`，该 DOM 节点彻底不渲染，不改动 `DesktopShell` 原有 4 项主导航结构）
  - 修改 `site/app/src/pages/SettingsPage.jsx`（新增两块：① **公共基础设施双层同步卡**——展示日历截止日/曲线数水位，并提供清晰分工的主次双操作：**主操作「从云端同步日历与基准曲线」**（调 `POST /api/public-infra/sync`，一键同步全部 3 张公共表，所有含纯 DM 桌面端均可用）与**次操作「从官网更新中债曲线」**（调阶段二 `POST /api/import/curves/sync`，直连中债官网公开 HTTP 更新曲线，不依赖 Wind 也不依赖云端，亦供管理员拉新后推云）；② 页面最底部克制的“管理员解锁”口令卡——免 `.env` 输入口令、展示 `429` 冷却倒计时或解锁状态）
  - 新建 `site/app/src/pages/AdminConsolePage.jsx`（独立管理员控制台：4 项 KPI 含 500 MB 容量占用与增量预估、剩余期限 4 档分布透视卡、含权与市场分布透视卡、云端精选券池浏览器与“按均衡规则初始化 ~100 只”按钮）
  - 新建 `site/app/src/components/CloudDiffDrawer.jsx`（两级预检 + 四类 Diff 分组勾选抽屉：`新增上传`、`增量补推`、`本地/云端数据差异（本地已删券 · 正常差异不报错）`、`公共基础设施更新`；确认后调用 `/api/admin/sync/execute` 并展示真实回执）

#### 2. 简明 TDD 核心用例清单（Red → Verify）
- **测试文件**：`site/app/tests/admin-console-ui.test.mjs`、`tests/e2e/phase3-admin-flow.spec.mjs`
- **核心 Red 用例**：
  1. `test_desktop_shell_hides_admin_nav_when_locked_and_shows_when_unlocked()`：未解锁时 `DesktopShell` 收到 `extraNavSlot={null}`、导航项数 `== 4` 且无 `云端发布控制台`；`status === 'UNLOCKED'` 后经 `extraNavSlot` 动态挂载第 5 项「云端发布控制台」与剩余天数徽章；点击“退出管理员”或收到 `401` 后立即回落至 4 项并跳转看板。
  2. `test_settings_unlock_card_handles_429_rate_limit_and_two_tier_public_sync()`：输错口令 mock 返回 `429` 时禁用提交并展示冷却倒计时；在未解锁/纯 DM 状态下，主操作「从云端同步日历与基准曲线」（`POST /api/public-infra/sync`）与次操作「从官网更新中债曲线」（`POST /api/import/curves/sync`）均能独立正常完成。
  3. `test_admin_console_renders_500mb_kpi_and_two_distribution_cards()`：渲染 `<AdminConsolePage />`，断言存在 500 MB 容量进度条、4 档剩余期限分布与含权/市场分布透视。
  4. `test_diff_drawer_shows_local_deleted_as_normal_diff_without_error()`：传入含 `local_deleted_diff` 的 Diff 数据，断言无红色报错横幅、默认不阻断发布按钮、勾选/取消勾选正确透传 `delete_bond_codes`。
- **Verify 命令**：
  ```bash
  cd site/app && npm test
  npx playwright test tests/e2e/phase3-admin-flow.spec.mjs
  ```

#### 3. 验收标准表（定性 + 定量）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 未解锁时普通同事完全看不到管理员导航与云端券池标签；免 `.env` 验密解锁后控制台直观呈现容量与分布透视；Diff 抽屉把本地删券作为正常数据差异呈现且可自主勾选；后台改密触发 `401` 时自动收起控制台无残留。 | 1. 未解锁时 `DesktopShell` 导航项数 `== 4`，`云端发布控制台` DOM 数 `== 0`；<br>2. 收到 `401` 后 `<= 1` 帧内自动清除控制台并切回看板；<br>3. 控制台必备透视维度（4 档期限 + 含权/市场 + 500 MB 容量）齐全率 = `100%`；<br>4. 含 `local_deleted_diff` 时错误告警数 `== 0`、发布按钮可用率 = `100%`；<br>5. 生产代码中 T4 产物（`.sim-bar`/`.tier`/`alert()`）`grep` 残留数 = `0`。 |

---

### Task 3.6 · Cloudflare Pages 100 只示意池部署 + GitHub Actions 3 天保活 + 免 `.env` 打包与收官验收

- **定位**：`准施工级` ｜ **前置依赖**：`Task 3.4`、`Task 3.5`
- **对应 Spec**：`G5(R5.1, R5.2)`、`G6(R6.1, R6.2)`、Spec §4 阶段三全部 3 条收官标志

#### 1. 精确文件与部署配置
- **新建/修改文件**：
  - 新建 `.github/workflows/supabase-keepalive.yml`：Cron `0 3 */3 * *`（每 3 天一次）+ `workflow_dispatch`，使用 `secrets.SUPABASE_URL` 与 `secrets.SUPABASE_ANON_KEY` 发送轻量只读请求 `POST /rest/v1/rpc/get_cloud_meta`，校验 HTTP `200` 且返回含 `sync_version`，失败自动标红告警。
  - 新建 `scripts/verify_phase3_acceptance.py`：一键串联验收脚本（`dist-cloud/` 物理隔离审计、桌面安装包免 `.env` 与零 `service_role` 二进制/文本审计、Supabase RLS 只读探针、Edge Function 限流与改密失效探针、100 只示意池发布后单券 `>1,000` 行 RPC 完整性校验）。
  - 修改桌面构建脚本（`site/app/vite.config.js`、`src-tauri/`、`backend/bond_observatory_sidecar.spec`）：编译期注入公开 `SUPABASE_URL` 与只读 `SUPABASE_ANON_KEY` 常量（不打包任何 `.env` 文件）。
  - Cloudflare Pages 构建配置：根目录 `site/app`，构建命令 `npm run build:cloud`，输出目录 `dist-cloud`，环境变量仅配置公开 `VITE_SUPABASE_URL` 与 `VITE_SUPABASE_ANON_KEY`。

#### 2. 简明 TDD / 验收核心用例清单（Red → Verify）
- **测试文件**：`tests/cloud/test_keepalive_and_packaging.py`
- **核心 Red 用例**：
  1. `test_keepalive_workflow_valid_cron_and_readonly_probe()`：解析 `.github/workflows/supabase-keepalive.yml`，断言 `cron` 间隔为 3 天（`*/3`）、支持 `workflow_dispatch`、仅引用 `SUPABASE_URL` 与 `SUPABASE_ANON_KEY`（严禁出现 `SERVICE_ROLE`）。
  2. `test_desktop_bundle_no_env_and_no_secrets()`：扫描最终 `.exe`/`.dmg` 解包产物与 `dist-local/`，断言存在公开 `SUPABASE_URL` 与 `anon` 公钥，**零命中** `service_role`、管理员口令或 `.env` 文件依赖。
  3. `test_cloud_live_100_bonds_rpc_and_cache_e2e()`（Playwright 针对 Cloudflare Pages 预览/正式 URL）：核验精选池 `~100` 只券可检索、单券全周期 `>1,000` 行无截断、二次访问 Network 零单券 RPC、双皮肤切换正常。
- **Verify 命令**：
  ```bash
  pytest tests/cloud/test_keepalive_and_packaging.py -v
  python3 scripts/verify_phase3_acceptance.py --cloud-url https://<your-pages-domain>
  ```

#### 3. 验收标准表（定性 + 定量）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| Cloudflare Pages 100 只示意版公网稳定只读运行，3 天定时保活防止免费库休眠；桌面端同包免 `.env` 交付，公钥注入安全无私密泄露；阶段三全量自动化验收绿色结项。 | 1. Cloudflare Pages 首屏可用且精选池券数 `>= 100`，`dist-cloud/` 桌面/管理代码残留数 = `0`；<br>2. `.github/workflows/supabase-keepalive.yml` 手动触发退出码 `== 0`，Cron 周期 `== 3 天`；<br>3. 桌面构建产物中 `service_role` / `.env` 依赖数 = `0`；<br>4. `scripts/verify_phase3_acceptance.py` 全部检查项 PASS，退出码 `== 0`。 |

---

## 4. 阶段三收官验收矩阵（对照 Spec §4 标志 1～3）

全部验收项为 `PASS` 方可宣告阶段三与整个三阶段工程全面结项：

| 验收项 ID | 对照 Spec §4 收官标志 | 映射任务 | 可执行验证动作 | 硬性通过标准（PASS 判据） |
| :--- | :--- | :---: | :--- | :--- |
| **P3-AC-01** | **标志 1**：权限隔离与云端物理裁剪（`R1.2`, `R5.2`） | `3.4`, `3.5`, `3.6` | 在全新无 `.env` 机器安装桌面端，未解锁态遍历全站并抓包；扫描 `dist-cloud/` 并访问公开网址检查 DOM 与双皮肤。 | 桌面普通端零管理员入口、零云端 6 张债券表请求、免 `.env` 启动；`dist-cloud/` 零侧栏/导入/浏览器/设置/管理/Tauri 残留；双皮肤与桌面端 100% 一致；T4 产物残留数 = `0`。 |
| **P3-AC-02** | **标志 1**：口令哈希、防爆破、改密即失效与防 CSRF（`R5.2`） | `3.1`, `3.2`, `3.3`, `3.5` | ① 连续输错口令触发限流；② 冷却后正确口令解锁；③ 外部网页向 `127.0.0.1` 管理接口发跨站请求；④ Supabase 后台改密后重启或点同步；⑤ 用 `anon key` 尝试直写业务表或读私有表。 | 连续输错返 `429`（单 IP 与全局均生效）；正确口令签发 7 天凭证；外部跨站因 `Origin` + `X-Local-Token` 返 `403`；改密后旧凭证下次复验立即 `401` 并隐藏控制台；`anon` 写业务表/读私有表 100% 被 RLS 拦截。 |
| **P3-AC-03** | **标志 2**：公共基础设施分层同步与断网兜底（`R5.1`） | `3.1`, `3.3`, `3.5` | ① 未解锁/纯 DM 普通端依次验证主操作「从云端同步日历与基准曲线」（`POST /api/public-infra/sync` 同步 3 张公共表）与次操作「从官网更新中债曲线」（`POST /api/import/curves/sync`）；② 断网重启桌面端并打开看板。 | 在线主操作免配置拉齐 3 张公共表且 0 次访问云端债券表，次操作直连官网更新曲线不依赖 Wind/云端；断网时静默回退内置 `calendar_fallback.json`，零报错弹窗。 |
| **P3-AC-04** | **标志 3**：控制台透视、Diff 正常展示本地删券与 100 只示意池发布（`R6.2`） | `3.2`, `3.3`, `3.5` | 本地删除 1 只已上云测试券后，执行均衡初始化（~100 只）→ 核对 500 MB 容量与期限/含权透视 → 预览 Diff → 分别测试不勾选与勾选本地删券并执行增量同步。 | 透视分布与容量预估准确；本地删券在 Diff 页作为正常“数据差异”展示且 0 报错（不勾选保留云端、勾选同步下架）；100 只示意券及公共表成功增量写入 9 张独立表，`sync_version` 递增。 |
| **P3-AC-05** | **标志 3**：公开网页破千行截断、IndexedDB 缓存与 3 天保活（`R6.1`, `R2.2`） | `3.1`, `3.4`, `3.6` | ① 公开网页查看全周期 `>1,000` 行活跃券走势、单券与多券分组筹码（`get_chips_distribution(p_bond_codes TEXT[])`）及逐笔分页；② 二次访问观测 Network 与 IndexedDB；③ 再次发布递增 `sync_version` 后刷新；④ 触发 GitHub Actions 保活工作流。 | 单券走势与单券/多券分组筹码经 RPC 一次聚合完整返回无 1,000 行截断，逐笔分页正常；二次访问 100% 命中 IndexedDB（0 次单券 RPC）；`sync_version` 递增后自动拉新；保活工作流绿色通过且 3 天 Cron 就绪。 |

---

## 附录：交接与二次修订关注点清单（Revision & Handoff Note）

> **致阶段一/二完工后回来修订与执行本计划的人或 AI**：本附录将阶段三拆为“绝不可碰的硬锚点”、“大概率需按真实代码微调的易变接缝”与“改完后的自检口诀”，帮助你用最短时间完成重基线且不改坏架构红线。

### A. 绝对不可改坏的“硬锚点”（Hard Anchors）

| 硬锚点 | 不可妥协的底层要求 | 常见踩坑警示 |
| :--- | :--- | :--- |
| **1. 9 表单一真源镜像 + RLS 只读** | 以阶段一 `backend/app/db/schema.sql` 为单一真源做 Postgres 方言镜像，确保 9 张独立业务表（`bonds`, `dm_trades`, `dm_valuations`, `wind_interbank_daily`, `dm_exchange_daily`, `historical_outstanding`, `market_calendar`, `curve_registry`, `benchmark_curves`）的表名、列名、可空性、CHECK 约束、主键与复合索引 100% 一致，绝不混表；`anon` 仅 `SELECT`。 | 切勿脱离 `schema.sql` 手写偏离约束的 DDL，切勿合并 `wind_interbank_daily` 与 `dm_exchange_daily`，或把 `market_calendar` 改回 `trading_calendar`；切勿给 `anon` 开任何写权限。 |
| **2. 同包免 `.env` 安全红线** | 桌面安装包仅内置公开 `SUPABASE_URL` + 只读 `SUPABASE_ANON_KEY`；零 `.env` 文件依赖、零 `service_role`、零明文口令。 | 切勿把 `service_role` 或测试口令写进 `vite.config.js`、`tauri.conf.json` 或 `sidecar_entry.py`。 |
| **3. 防爆破 + 7 天受限文件凭证改密即失效** | 服务端加盐慢哈希校验 + 单 IP/全局双维度限流（`429`）+ 7 天 Token 绑定 `passcode_version` 并落盘至 `backend/app/paths.py` 受限加密文件（`0600` / Windows DPAPI，零 `keyring`）+ 启动/每日/写前三时机复验（`401` 即清凭证隐藏控制台）。 | 切勿仅在前端校验口令、重新引入 `keyring` 依赖，或签发不校验 `passcode_version` 的长效静态 JWT（会导致后台改密后旧端仍能写库 7 天）。 |
| **4. 本地防 CSRF 护城河** | 本地 FastAPI 仅绑 `127.0.0.1`，所有 `/api/admin/*` 与 `/api/public-infra/sync` 路由必须经过 `LocalSecurityMiddleware`（`Origin` 白名单 + `X-Local-Token`）。 | 切勿为调试方便把 `/api/admin/*` 加入中间件白名单或开启 `allow_origins=["*"]`。 |
| **5. Diff 本地删券不报错** | 云端在架但本地已删的券，必须归类为正常 `local_deleted_diff` 差异项由管理员自主勾选是否同步下架。 | 切勿在预检阶段对缺失本地记录的云端券抛出 `400`/`500` 或禁用发布按钮。 |
| **6. 云端 `main.cloud.jsx` 物理隔离与占位替换** | `main.cloud.jsx` 直接用实现 `ObservatoryAdapter` 的 `supabaseCloudAdapter.js` 替换阶段一 `cloudPlaceholderAdapter.js`；`dist-cloud/` 编译期物理裁剪，零侧栏、零占位适配器、零桌面业务代码、零管理员代码、零 Tauri 依赖。 | 切勿用 `if (!isCloud)` 在同一 bundle 中做运行时隐藏应付隔离，切勿在 `dist-cloud/` 中残留 `cloudPlaceholderAdapter`。 |

### B. 阶段一/二完工后大概率需要同步修订的“易变接缝”（Volatile Seams）

| 易变接缝 | 触发修订的典型变化 | 二次修订时的同步动作 |
| :--- | :--- | :--- |
| **1. `ObservatoryAdapter` 返回体字段细节** | 5 个契约方法（`getMeta`/`queryBasket`/`listIssuers`/`getSelection`/`getTradesPage`）与 `cloudPlaceholderAdapter.js` 替换已锁定，但 `coverageAlerts` 或 `ChipsPanel.jsx` 多券分组返回字段结构在阶段一/二落地后可能有字段级微调。 | 打开真实 `localApiAdapter.js`、`Observatory.jsx` 与 `ChipsPanel.jsx`，将 `Task 3.4` 的 `supabaseCloudAdapter.js` 与 `get_bond_series_bundle` / `get_chips_distribution(p_bond_codes TEXT[])` 返回 JSON 字段 1:1 对齐。 |
| **2. `extraNavSlot` 视觉样式与双层同步卡布局** | 后端路径已锁定为 `backend/app/services/cloud_sync.py` 与 `backend/app/routers/admin.py`，`DesktopShell` 已锁定 `extraNavSlot` Prop，但徽章样式、设置页主/次同步按钮排布（`POST /api/public-infra/sync` vs 阶段二 `POST /api/import/curves/sync`）需贴合阶段一/二真实组件库。 | 核对 `backend/app/main.py` 路由注册顺序、`DesktopShell.jsx` 的 `extraNavSlot` 渲染容器样式，以及 `SettingsPage.jsx` 的公共设施双层同步卡与底部解锁卡布局。 |
| **3. 500 MB 容量实测单券均值** | 阶段二接入真实 DM + Wind 全周期数据后，单只活跃券（含 `dm_trades` 逐笔与索引膨胀）在 Postgres 中的真实体积会比静态估算更准。 | 用阶段二真实库跑一次 100 只抽样上传，实测 `get_admin_db_footprint()` 单券均值，校准 `Task 3.3` / `3.5` 的容量预估系数与 500～800 只扩容上限提示。 |
| **4. 公开流量与边缘缓存扩展** | 若公开 Demo 访问量上升，单纯靠浏览器 IndexedDB 仍可能在首次冷访问时消耗 Supabase Free 5 GB 月度出站流量。 | 评估是否在 `Task 3.6` 叠加 **Cloudflare Pages Functions 边缘缓存**（按 `sync_version` 缓存 `get_bond_series_bundle` / `get_chips_distribution` 响应），无需改动 9 表与前端业务代码。 |
| **5. 阶段二受限加密存储工具导入对齐** | 已确定弃用 `keyring`，统一采用 `backend/app/paths.py` 应用数据目录下的系统受限加密文件（macOS/Linux `0600`、Windows 原生 DPAPI），但阶段二最终落地的具体工具模块名/函数签名需开工前核对一次。 | 在 §0 Re-baseline 核对阶段二 DM 凭证共用的底层加密存储模块路径与接口签名，直接让 `AdminTokenStore` 复用，避免重复实现两套加密读写。 |

### C. 修订后的自检口诀（5 问防跑偏）

完成二次修订并准备开工前，对照 **Spec `G5`/`G6`** 与 **阶段一/二真实代码** 逐一核对这 5 个问题，全部答“是”即可开工：

1. **表名与单一真源齐不齐？** —— `001_init.sql` 是否以 `backend/app/db/schema.sql` 为单一真源做 Postgres 方言镜像，9 张表的表名、列名、可空性、CHECK 约束、主键与复合索引逐字一致（尤其是 `market_calendar`、`wind_interbank_daily.fetch_status` 与 `historical_outstanding.is_approx`）？
2. **公私边界与双层同步严不严？** —— 普通端是不是零 `.env`、未解锁时 `extraNavSlot={null}` 零管理员 DOM、零触碰云端 6 张债券表，且公共设施主操作（`/api/public-infra/sync`）与次操作（`/api/import/curves/sync`）分工清晰？`main.cloud.jsx` 是否已用 `supabaseCloudAdapter.js` 替换 `cloudPlaceholderAdapter.js` 且 `dist-cloud/` 零桌面/占位/管理/Tauri 残留？
3. **三道安全锁与加密存储全不全？** —— 服务端加盐哈希+IP/全局 `429` 限流、7 天 Token 落盘 `paths.py` 受限加密文件（`0600`/DPAPI，零 `keyring`）且改密即 `401` 隐藏控制台、本地 FastAPI（统一在 `backend/app/` 下）`Origin` + `X-Local-Token` 防 CSRF，有没有少任何一条？
4. **删券差异报错没？** —— 本地删了已上云的券，`compute_cloud_diff` 和 `CloudDiffDrawer` 是不是当正常“数据差异”展示且允许不勾选继续发布？
5. **免费稳态三件套在不在？** —— 单券走势与单券/多券分组筹码走批量聚合 RPC（`get_chips_distribution(p_bond_codes TEXT[], ...)` 破 1,000 行截断）、浏览器 IndexedDB + `sync_version` 缓存、GitHub Actions 每 3 天保活，三件套是不是全都有自动化验证用例？
