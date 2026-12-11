# Bond Observatory 阶段一实施计划（TDD 施工级细纲 · 本地底座与展示闭环）

- **计划文件**：`docs/superpowers/plans/plan-phase1-local-core.md`
- **对应阶段**：阶段一（本地底座与展示闭环：复用已有数据，不接外部采集源）
- **上游基准**：
  - 定稿设计说明书：`docs/superpowers/specs/2026-12-06-local-cloud-architecture-design.md`（v2.3）
  - 交互线稿：`docs/superpowers/specs/2026-12-06-ui-wireframe-v3.html`
  - 仓库基线：`bond-observatory`（React 19 + Vite 8 + Python 3.11+ + Tauri v2）
- **覆盖大目标**：`G1`（零门槛桌面交付与全站双皮肤）、`G2`（2 万～7 万券高性能分析看板）、`G4`（本地 9 表检视/清理与双格式数据包流转），并预埋 `G3` / `G5` 的 9 业务表 + 3 运行表底座、统一异步适配器契约、管理员导航槽位与双物理入口骨架。
- **工程纪律**：全阶段 8 个任务严格执行 **TDD（Red 先写失败测试 → Green 最小完备实现 → Refactor & Verify 绿灯验证）**，每一任务均须同时通过定性与定量验收，方可向下游合并。

---

## 0. HTML 线稿参考置信度分级表（T1 / T2 / T3 / T4）

多 worktree 并行施工时，严格按本表解读 `2026-12-06-ui-wireframe-v3.html`：

| 分级 | 置信度 | 对应线稿标注 | 施工准则 | 阶段一强约束清单 |
| :--- | :---: | :---: | :--- | :--- |
| **T1 · 核心强约束（Must Match）** | **100%** | `L1` | 必须 100% 严格一致，不得擅自修改配色语义、信息架构或安全隔离红线。 | 1. **双皮肤全覆盖**：`claude-paper`（默认暖陶液态玻璃：`--bg-base:#f6f3ec`, `--terracotta:#d97757`, `--slate:#3b5978`）与 `codex-crisp`（纯净亮白扁平：`--bg-base:#ffffff`, `--glass-sidebar:#f7f7f8`, `--terracotta:#2563eb`, `--blur:none`），覆盖全站含 `Plots.jsx` / `ChipsPanel.jsx` / `Observatory.jsx` 原生 SVG 与导出 SVG。<br>2. **等宽数字**：代码、日期、价格、收益率、面额、行号统一 `font-variant-numeric: tabular-nums`。<br>3. **克制导航与形态隔离**：桌面端左侧固定 **4 项主导航**（`分析看板`、`数据导入`、`数据集浏览器`、`设置`），**无彭博式全局快捷命令框**；云端入口物理无左侧栏，打开即看板。<br>4. **零第三方标识**：彻底清除 ChatGPT / OpenAI / `DataAppShell` / `useDataApp` / `data-app-snapshot-sha256`。<br>5. **未解锁零管理员元素**：阶段一与普通模式 DOM/构建产物中零管理员按钮、云端标签或发布入口。<br>6. **双口径提示条**：仅在所选券存在 `is_approx=1`（DM 近似存量）或银行间券存在 Wind 缺失区间时提示；Wind `fetch_status='NO_TRADE'` 严禁报警。 |
| **T2 · 结构与能力参考（Flexible Layout）** | **70%** | `L2` | 信息维度与操作能力必须齐全，列宽、筛选条排布、抽屉/弹窗形态与分页密度可按组件工程最佳实践优化。 | 1. 选券器筛选排布、分页控件样式与虚拟滚动行高。<br>2. 数据集浏览器 9 表分离明细 Tab 排布、日期过滤条位置、数据包抽屉形态与删除二次确认框样式。<br>3. 看板工具条折叠/展开细节与设置页卡片栅格比例。 |
| **T3 · 占位示意（Mock）** | **0%** | `L3` | 严禁作为功能或视觉验收依据，必须替换为真实数据与真实组件。 | 1. 虚线图表占位框 `.wire-chart`（真实实现必须复用 `Plots.jsx` / `ChipsPanel.jsx` / `Observatory.jsx` 原生 SVG）。<br>2. 模拟券数（`1,141 券`）、模拟冲突数（`68 处`）、假进度条与假日志。 |
| **T4 · 非设计连带产物（严禁照搬）** | **禁止** | 无（工具层） | 严禁以任何形式进入生产代码或测试页面。 | 1. 线稿顶部黑色 `.sim-bar` 模式切换条。<br>2. `.tier`（`L1/L2/L3` 徽章）与 `.tier-legend` 图例条。<br>3. 内联 `onclick`、`alert()`、`classList.toggle` 及静态假表格 HTML。 |

---

## 1. 阶段一已入库黄金样本基线（Golden Bond Fixture）与 SHA-256 校验

为确保多 worktree 与 CI 共享**字节级一致**的数据起点（同时作为 **① 全链路单元/E2E 夹具** 与 **② 桌面安装包冷启动内置样本**），黄金样本库与兜底日历**均已提交至 Git 仓库基线（commit `21a3a4d`）**：

- `backend/resources/golden_observatory.sqlite`：包含 **20～30 只真实债券**，固定由 **10 只必选核心验收券（含 3 项边界注入）** + **10～20 只跨市场/多发行人均衡扩展券** 组成；
- `backend/resources/golden_observatory.sqlite.sha256`：样本库 64 位小写 hex 校验摘要；
- `backend/resources/golden_manifest.json`：样本库元数据清单（记录完整 20～30 只债券代码、10 只核心券角色、3 项边界注入与构建摘要）；
- `backend/resources/fallback_calendar.json`：已转换为新字典格式并补齐 `BJ` 市场与 `2027-12-31` 截止日的兜底交易日历。

禁止任何 worktree 擅自增删或覆盖上述已入库基线文件。

### 1.1 10 只必选核心验收券名单与专项验收职责（外加 10～20 只均衡扩展券见 `golden_manifest.json`）

| 序号 | 债券代码 | 市场 | 简称 / 说明 | 阶段一专项验收职责 |
| :---: | :--- | :---: | :--- | :--- |
| 1 | `149975.SZ` | SZ | 22万科05 | 交易所基准券、冷启动默认篮成员 |
| 2 | `149358.SZ` | SZ | 含行权余额用例 | 验收 `historical_outstanding` 精确行权余额变动与换手率计算 |
| 3 | `148438.SZ` | SZ | 23珠华01（含 YTE） | 验收含权债 YTM / YTE 双收益率与基准利差计算 |
| 4 | `148775.SZ` | SZ | 24珠华01（说明书案例券） | 验收走势图、筹码分布与逐笔明细核对 |
| 5 | `240531.SH` | SH | 3+N 永续债 | **夹具专项注入**：`historical_outstanding.is_approx = 1`（`DM发行规模近似`），验收看板**“DM 近似存量”提示条** |
| 6 | `232480106.IB` | IB | 银行间正常覆盖券 | 银行间 DM 估值/逐笔 + Wind 日量价完整覆盖基线 |
| 7 | `232480033.IB` | IB | 银行间正常覆盖券 | 银行间多券对比与量能堆积验收 |
| 8 | `232680045.IB` | IB | 银行间无成交日用例 | **夹具专项注入**：`wind_interbank_daily` 显式写入 >=2 个 `fetch_status='NO_TRADE'`（数值全 `NULL`）交易日，验收**`NO_TRADE` 不报警** |
| 9 | `232480007.IB` | IB | 银行间 Wind 缺失区间用例 | **夹具专项注入**：保留 >=15 个连续交易日有 `dm_valuations` 但无 `wind_interbank_daily` 行，验收**“缺 Wind 银行间日量价”提示条** |
| 10 | `102682614.IB` | IB | 银行间补充券 | 验收多发行人筛选、数据包同键冲突对比与日期段删除 |

### 1.2 基线校验、冷启动拷贝与压测隔离机制

- **已入库基线文件（commit `21a3a4d`）**：`backend/resources/golden_observatory.sqlite`、`backend/resources/golden_observatory.sqlite.sha256`、`backend/resources/golden_manifest.json`、`backend/resources/fallback_calendar.json`。
- **基线确定性与完整性校验**：
  1. 全部 9 张业务表已按主键升序固化写入、时间戳统一为 `'2026-12-06T00:00:00Z'`、无 `NaN` / `Infinity` 且已执行 `PRAGMA wal_checkpoint(TRUNCATE); PRAGMA journal_mode=DELETE; VACUUM;`；
  2. 开发与 CI 不再依赖仓库外目录现场重建样本，直接运行 `python scripts/build_golden_fixture.py --verify-only` 校验 `.sqlite` / `.sha256` / `golden_manifest.json` / `fallback_calendar.json` 的哈希与完整性；
  3. 桌面端冷启动初始化直接原子拷贝内置 `golden_observatory.sqlite` 至用户数据目录，并校验 `PRAGMA quick_check` 与 `PRAGMA user_version == 2`（`schema_meta['schema_version'] == '2'`）。
- **压测数据隔离**：`scripts/gen_stress_catalog.py` 基于 `golden_observatory.sqlite` 复制至 `.tmp/stress_50k.sqlite`（已入 `.gitignore`，严禁提交 Git），使用固定种子 `--seed 20261206` 补齐至 50,000 只债券（保留全部 20～30 只黄金样本）及近 60 个交易日轻量化日频量价行，专供分页排序压测。

---

## 2. 任务依赖 DAG 与并行施工排布（Task 1.1 ～ Task 1.8）

### 2.1 准确依赖 DAG 表

| 任务编号 | 任务名称 | 前置依赖 | 并行波次与可并行说明 | 对应 Spec 目标 |
| :---: | :--- | :---: | :--- | :--- |
| **Task 1.1** | 跨平台应用数据目录与 9+3 SQLite 完整 DDL | 无 | **Wave 1**（可与 `Task 1.5` 同步开工） | `G1(R1.1)`, `G2(R2.2/R2.3)`, `G3(预埋)`, `G4(R4.1)` |
| **Task 1.2** | 已入库黄金样本与 2027 兜底日历完整性校验 + 5 万合成压测生成器 + 冷启动初始化 | `1.1` | **Wave 2**（可与 `Task 1.5` 并行） | `G1(R1.1)`, `G2(R2.2/R2.3)`, `G5(R5.1)` |
| **Task 1.3** | FastAPI 骨架 + Origin/Token 防 CSRF 中间件 + 债券篮分页检索与 9 表只读/删除路由 | `1.1`, `1.2` | **Wave 3**（可与 `Task 1.5` 并行） | `G2(R2.1/R2.2/R2.3)`, `G4(R4.1)`, `G5(R5.2)` |
| **Task 1.4** | `.xlsx` / `.sqlite` 双格式本地数据包校验导入导出引擎及对应 API 路由 | `1.1`, `1.2`, `1.3` | **Wave 4**（可与 `Task 1.6` 完全并行） | `G4(R4.2)` |
| **Task 1.5** | 前端彻底去壳与废除旧保护门禁 + 统一异步适配器契约与云端占位适配器 + 双物理入口 + 双皮肤主题底座 + 桌面端 4 项导航（含预留槽位） | 无（联调时依赖 `1.3`） | **Wave 1**（可与 `1.1` / `1.2` / `1.3` / `1.4` 独立并行开发与单测） | `G1(R1.2)`, `G2(R2.1/R2.2)`, `G5(R5.2)` |
| **Task 1.6** | 分析看板接入后端分页与虚拟滚动 + 原生 SVG（`Plots.jsx` / `ChipsPanel.jsx` / `Observatory.jsx`）双皮肤全覆盖 + 双口径提示条 | `1.3`, `1.5` | **Wave 4**（可与 `Task 1.4` 并行） | `G1(R1.2)`, `G2(R2.1/R2.2/R2.3)` |
| **Task 1.7** | 数据集浏览器（9 表分离明细、按日期过滤、整券/区间删）+ 双格式数据包导入导出与冲突清单 UI + 设置页 | `1.3`, `1.4`, `1.5` | **Wave 5**（依赖 `1.4` 与 `1.5`，可与 `1.6` 尾声收口并行） | `G1(R1.2)`, `G4(R4.1/R4.2)`, `G5(R5.2)` |
| **Task 1.8** | 最小 Tauri v2 + PyInstaller Sidecar 双端打包与阶段一全量收官验收 | `1.2`, `1.6`, `1.7` | **Wave 6**（阶段一总装与最终收官闸门） | `G1(R1.1)`, Spec §4 全部 4 条收官标志 |

### 2.2 关键路径与并行策略

- **后端关键路径**：`1.1 → 1.2 → 1.3 → 1.4 → 1.7 → 1.8`
- **前端并行路径**：`1.5` 零前置立即启动（使用 mock adapter 完成去壳、双入口、ThemeProvider 与 4 项导航单测），待 `1.3` 就绪即刻汇入 `1.6`，待 `1.4` 就绪即刻汇入 `1.7`，最终在 `1.8` 汇合打包。

---

## 3. 逐任务 TDD 施工细纲与验收标准（Task 1.1 ～ Task 1.8）

### Task 1.1 · 跨平台应用数据目录与 9+3 SQLite 完整 DDL

- **前置依赖**：无
- **对应需求**：`G1(R1.1)`、`G2(R2.2/R2.3)`、`G3`（预埋单活锁与断点表）、`G4(R4.1)`、Spec §2.3 核心数据口径红线

#### 1. Red（先写失败测试）
- **新建测试文件**：`tests/backend/test_db_schema.py`
- **核心测试函数与失败断言**：
  1. `test_resolve_data_dir_priority(monkeypatch, tmp_path)`：验证 `BOND_OBS_DATA_DIR` 覆盖默认目录；分别模拟 `win32`/`darwin`/`linux` 返回正确路径，并验证 `resolve_resource_path("schema.sql")` 在 `sys._MEIPASS` 存在与不存在时均定位准确。
  2. `test_init_db_creates_9_plus_3_tables(tmp_path)`：对空路径调用 `init_database(db_path)`，断言 `sqlite_master` 包含全部 12 张表（9 业务表 + 3 运行表）、11 个索引，`PRAGMA user_version == 2`，`PRAGMA journal_mode == 'wal'`，`PRAGMA foreign_keys == 1`，`schema_meta['schema_version'] == '2'`。
  3. `test_wind_no_trade_check_constraint(tmp_path)`：插入 `wind_interbank_daily(bond_code='232680045.IB', trade_date='2026-03-02', fetch_status='NO_TRADE', avg_clean_price=100.5, ...)` 必须抛出 `sqlite3.IntegrityError`；插入三数值列全 `None` 时成功。
  4. `test_dm_trades_dedup_hash_same_second_idempotent()`：同一秒同渠道同报价 3 笔成交传入 `assign_dedup_hashes(rows)`，断言分配 `seq_in_bucket = 1, 2, 3` 且生成 3 个不同 64 位 hex `dedup_hash`；重复执行生成完全一致的 3 个哈希（幂等）。
  5. `test_cascade_delete_bond_clears_children(tmp_path)`：删除 `bonds` 中 `149975.SZ` 后，断言 `dm_trades`、`dm_valuations`、`dm_exchange_daily`、`historical_outstanding` 关联行数为 `0`。
  6. `test_single_active_import_plan_partial_unique_index(tmp_path)`：连续插入两条 `status='RUNNING'` 与 `status='PAUSED_CAPTCHA'` 的 `import_plans` 记录，第二条必须触发 `sqlite3.IntegrityError`；插入多条 `COMPLETED`/`ABANDONED` 允许通过。
  7. `test_open_corrupt_db_raises_error(tmp_path)`：向 `.sqlite` 文件写入随机损坏字节后调用 `open_connection(db_path)`，必须抛出 `DatabaseCorruptError`。
- **预期红灯**：运行 `pytest tests/backend/test_db_schema.py` 报 `ModuleNotFoundError: No module named 'backend.app.paths'`。

#### 2. Green（具体实现步骤）
1. **新建 `backend/app/paths.py`**：
   - `get_data_dir() -> Path`：优先读取 `os.environ.get("BOND_OBS_DATA_DIR")`；否则按平台返回 Windows `%APPDATA%\BondObservatory`、macOS `~/Library/Application Support/BondObservatory`、Linux `${XDG_DATA_HOME:-~/.local/share}/BondObservatory`，自动 `mkdir(parents=True, exist_ok=True)`。
   - `get_db_path() -> Path`：返回 `get_data_dir() / "observatory_v2.sqlite"`。
   - `resolve_resource_path(rel_path: str) -> Path`：若 `getattr(sys, "_MEIPASS", None)` 存在，返回 `Path(sys._MEIPASS) / "resources" / rel_path`，否则返回 `Path(__file__).resolve().parents[1] / "resources" / rel_path`。
2. **新建 `backend/app/db/schema.sql`**（完整 9 业务表 + 3 运行表 + 11 索引）：
   ```sql
   -- 9 张独立业务表（与云端 Supabase 严格同构，数据源绝不混表）
   CREATE TABLE IF NOT EXISTS bonds (
     bond_code TEXT PRIMARY KEY,
     short_name TEXT NOT NULL,
     issuer TEXT NOT NULL,
     market TEXT NOT NULL CHECK (market IN ('IB','SH','SZ','BJ')),
     category TEXT,
     bond_type TEXT,
     issue_method TEXT CHECK (issue_method IS NULL OR issue_method IN ('公募','私募')),
     issue_date TEXT,
     interest_start TEXT,
     maturity_date TEXT,
     first_exercise_date TEXT,
     issue_size_wan REAL,
     term_structure TEXT,
     callable_flag INTEGER NOT NULL DEFAULT 0 CHECK (callable_flag IN (0,1)),
     perpetual_flag INTEGER NOT NULL DEFAULT 0 CHECK (perpetual_flag IN (0,1)),
     cashflow_flag INTEGER NOT NULL DEFAULT 0 CHECK (cashflow_flag IN (0,1)),
     historical_terms_json TEXT,
     waves_json TEXT,
     extra_json TEXT,
     updated_at TEXT NOT NULL
   );

   CREATE TABLE IF NOT EXISTS dm_trades (
     dedup_hash TEXT PRIMARY KEY,
     bond_code TEXT NOT NULL REFERENCES bonds(bond_code) ON DELETE CASCADE,
     trade_date TEXT NOT NULL,
     trade_time TEXT NOT NULL,
     channel TEXT NOT NULL,
     clean_price REAL,
     ytm_pct REAL,
     yte_pct REAL,
     display_yield_pct REAL,
     yield_basis TEXT CHECK (yield_basis IS NULL OR yield_basis IN ('YTM','YTE','RAW')),
     tenor_years REAL,
     tenor_source TEXT,
     volume_wan REAL,
     seq_in_bucket INTEGER NOT NULL DEFAULT 1,
     price_flag TEXT,
     source_json TEXT,
     imported_at TEXT NOT NULL
   );

   CREATE TABLE IF NOT EXISTS dm_valuations (
     bond_code TEXT NOT NULL REFERENCES bonds(bond_code) ON DELETE CASCADE,
     trade_date TEXT NOT NULL,
     clean_price REAL,
     ytm_pct REAL,
     yte_pct REAL,
     tenor_years REAL,
     tenor_source TEXT,
     valuation_source TEXT NOT NULL DEFAULT 'DM中债估值',
     source_json TEXT,
     imported_at TEXT NOT NULL,
     PRIMARY KEY (bond_code, trade_date)
   );

   CREATE TABLE IF NOT EXISTS wind_interbank_daily (
     bond_code TEXT NOT NULL REFERENCES bonds(bond_code) ON DELETE CASCADE,
     trade_date TEXT NOT NULL,
     fetch_status TEXT NOT NULL CHECK (fetch_status IN ('OK','NO_TRADE')),
     avg_clean_price REAL,
     face_volume_wan REAL,
     amount_wan REAL,
     source_label TEXT NOT NULL DEFAULT 'Wind Excel',
     source_json TEXT,
     imported_at TEXT NOT NULL,
     PRIMARY KEY (bond_code, trade_date),
     CHECK (
       (fetch_status = 'NO_TRADE' AND avg_clean_price IS NULL AND face_volume_wan IS NULL AND amount_wan IS NULL)
       OR (fetch_status = 'OK')
     )
   );

   CREATE TABLE IF NOT EXISTS dm_exchange_daily (
     bond_code TEXT NOT NULL REFERENCES bonds(bond_code) ON DELETE CASCADE,
     trade_date TEXT NOT NULL,
     avg_clean_price REAL,
     face_volume_wan REAL,
     amount_wan REAL,
     trade_count INTEGER,
     source_label TEXT NOT NULL DEFAULT 'DM交易所日聚合',
     source_json TEXT,
     imported_at TEXT NOT NULL,
     PRIMARY KEY (bond_code, trade_date)
   );

   CREATE TABLE IF NOT EXISTS historical_outstanding (
     bond_code TEXT NOT NULL REFERENCES bonds(bond_code) ON DELETE CASCADE,
     trade_date TEXT NOT NULL,
     outstanding_wan REAL NOT NULL,
     is_approx INTEGER NOT NULL DEFAULT 0 CHECK (is_approx IN (0,1)),
     source_label TEXT NOT NULL,
     imported_at TEXT NOT NULL,
     PRIMARY KEY (bond_code, trade_date)
   );

   CREATE TABLE IF NOT EXISTS market_calendar (
     market TEXT NOT NULL CHECK (market IN ('IB','SH','SZ','BJ')),
     trade_date TEXT NOT NULL,
     is_open INTEGER NOT NULL CHECK (is_open IN (0,1)),
     source TEXT NOT NULL DEFAULT 'fallback',
     PRIMARY KEY (market, trade_date)
   );

   CREATE TABLE IF NOT EXISTS curve_registry (
     curve_id TEXT PRIMARY KEY,
     family TEXT NOT NULL UNIQUE,
     curve_type TEXT,
     tenors_json TEXT NOT NULL,
     coverage_end TEXT,
     updated_at TEXT NOT NULL
   );

   CREATE TABLE IF NOT EXISTS benchmark_curves (
     curve_id TEXT NOT NULL REFERENCES curve_registry(curve_id) ON DELETE CASCADE,
     trade_date TEXT NOT NULL,
     tenor_years REAL NOT NULL,
     yield_pct REAL NOT NULL,
     source_json TEXT,
     PRIMARY KEY (curve_id, trade_date, tenor_years)
   );

   -- 3 张本地运行表（绝不同步云端）
   CREATE TABLE IF NOT EXISTS schema_meta (
     key TEXT PRIMARY KEY,
     value TEXT NOT NULL,
     updated_at TEXT NOT NULL
   );

   CREATE TABLE IF NOT EXISTS import_plans (
     plan_id TEXT PRIMARY KEY,
     status TEXT NOT NULL CHECK (status IN ('DRAFT','RUNNING','PAUSED_CAPTCHA','PAUSED_USER','COMPLETED','ABANDONED')),
     channel_mode TEXT NOT NULL CHECK (channel_mode IN ('DM_WIND','DM_ONLY')),
     backfill_wind_gaps INTEGER NOT NULL DEFAULT 0 CHECK (backfill_wind_gaps IN (0,1)),
     date_start TEXT NOT NULL,
     date_end TEXT NOT NULL,
     total_bonds INTEGER NOT NULL DEFAULT 0,
     completed_bonds INTEGER NOT NULL DEFAULT 0,
     failed_bonds INTEGER NOT NULL DEFAULT 0,
     created_at TEXT NOT NULL,
     updated_at TEXT NOT NULL
   );

   CREATE TABLE IF NOT EXISTS import_plan_items (
     plan_id TEXT NOT NULL REFERENCES import_plans(plan_id) ON DELETE CASCADE,
     bond_code TEXT NOT NULL,
     action_type TEXT NOT NULL CHECK (action_type IN ('FULL','INCREMENTAL','WIND_GAP_ONLY','SKIP')),
     status TEXT NOT NULL CHECK (status IN ('PENDING','RUNNING','DONE','FAILED','SKIPPED')),
     target_start TEXT,
     target_end TEXT,
     checkpoint_json TEXT,
     error_message TEXT,
     updated_at TEXT NOT NULL,
     PRIMARY KEY (plan_id, bond_code)
   );

   -- 复合索引与单活约束
   CREATE INDEX IF NOT EXISTS idx_bonds_issuer_market ON bonds(issuer, market);
   CREATE INDEX IF NOT EXISTS idx_bonds_market_maturity ON bonds(market, maturity_date);
   CREATE INDEX IF NOT EXISTS idx_bonds_short_name ON bonds(short_name);
   CREATE INDEX IF NOT EXISTS idx_dm_trades_bond_date ON dm_trades(bond_code, trade_date);
   CREATE INDEX IF NOT EXISTS idx_dm_valuations_date_bond ON dm_valuations(trade_date, bond_code);
   CREATE INDEX IF NOT EXISTS idx_wind_ib_date_status ON wind_interbank_daily(trade_date, fetch_status, bond_code);
   CREATE INDEX IF NOT EXISTS idx_dm_ex_date_bond ON dm_exchange_daily(trade_date, bond_code);
   CREATE INDEX IF NOT EXISTS idx_hist_out_approx ON historical_outstanding(bond_code, is_approx, trade_date);
   CREATE INDEX IF NOT EXISTS idx_calendar_date ON market_calendar(trade_date, market, is_open);
   CREATE INDEX IF NOT EXISTS idx_bench_curves_date ON benchmark_curves(curve_id, trade_date);
   CREATE UNIQUE INDEX IF NOT EXISTS idx_import_plans_single_active
     ON import_plans(1) WHERE status IN ('RUNNING','PAUSED_CAPTCHA','PAUSED_USER');
   ```
3. **新建 `backend/app/db/connection.py`**：
   - 定义 `class DatabaseCorruptError(RuntimeError)`、`class SchemaVersionMismatchError(RuntimeError)`。
   - `init_database(db_path: Path) -> None`：连接后执行 `PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000;`、加载 `schema.sql`、写入 `PRAGMA user_version = 2` 及 `schema_meta('schema_version', '2')`。
   - `open_connection(db_path: Path, readonly: bool = False) -> sqlite3.Connection`：非只读模式执行 `PRAGMA quick_check`（非 `'ok'` 抛 `DatabaseCorruptError`）并校验 `user_version == 2`；每次连接强制开启 `PRAGMA foreign_keys = ON`。
4. **新建 `backend/app/db/dedup.py`**：
   - `compute_quote_key(row: dict) -> str`：规范化 `(clean_price, ytm_pct, yte_pct, volume_wan)` 至固定 6 位小数字符串（`None` 记 `""`）。
   - `assign_dedup_hashes(rows: list[dict]) -> list[dict]`：按 `(bond_code, trade_date, trade_time, channel, quote_key)` 分桶递增 `seq_in_bucket`（从 1 开始），计算 `SHA-256(f"{bond_code}|{trade_date}|{trade_time}|{channel}|{quote_key}|{seq_in_bucket}")`。

#### 3. Refactor & Verify（绿灯验证）
```bash
pytest tests/backend/test_db_schema.py -v
```
- **预期输出**：`7 passed in < 1.0s`，退出码 `0`。

#### 4. 验收条件（对照 Spec §2.3, G1/R1.1, G2/R2.3, G4/R4.1）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| Windows/macOS/Linux 自动寻址用户数据目录，PyInstaller 打包态与源码态无缝切换资源路径；9 张业务表彻底分表存储、不混表；损坏数据库在启动阶段立即阻断而非静默脏写；同秒多笔无编号 DM 成交既不误合并又能幂等去重。 | 1. `sqlite_master` 业务表数 = `9`，运行表数 = `3`，索引数 = `11`；<br>2. `PRAGMA user_version` = `2`，`PRAGMA foreign_keys` = `1`，`PRAGMA journal_mode` = `'wal'`；<br>3. `wind_interbank_daily` 写入 `NO_TRADE` + 非空价格触发 `IntegrityError`（通过率 100%）；<br>4. 同秒 3 笔同报价成交生成 3 个唯一 64 位 SHA-256 哈希，重跑 2 次哈希集合交集 = `3`；<br>5. 删除主表 1 只券后 4 张子表关联残留行数 = `0`；<br>6. 并发插入第 2 条活跃 `import_plans` 触发 `IntegrityError`。 |

---

### Task 1.2 · 已入库黄金样本与 2027 兜底日历完整性校验 + 5 万合成压测生成器 + 冷启动初始化

- **前置依赖**：`Task 1.1`
- **对应需求**：`G1(R1.1)`（冷启动直接拷贝内置黄金样本并校验版本）、`G2(R2.2/R2.3)`（大库压测、双口径与 `NO_TRADE` 夹具）、`G5(R5.1)`（断网兜底日历至 2027-12-31）

#### 1. Red（先写失败测试）
- **新建测试文件**：`tests/backend/test_golden_fixture.py`
- **核心测试函数与失败断言**：
  1. `test_fallback_calendar_covers_2019_to_2027_four_markets()`：校验已入库 `backend/resources/fallback_calendar.json` 为新字典格式（`{"version":"2027-12-31","markets":{"IB":{...},"SH":{...},"SZ":{...},"BJ":{...}}}`），同时覆盖 `IB`/`SH`/`SZ`/`BJ` 四市场，起止日期覆盖 `2019-01-01` 至 `2027-12-31`，且包含 `is_open=0`（节假日/周末）与 `is_open=1`（交易日，含 `IB` 调休周末开市日）。
  2. `test_golden_fixture_20_to_30_bonds_manifest_and_sha256()`：校验已入库 `backend/resources/golden_observatory.sqlite` 实际 SHA-256 严格等于 `golden_observatory.sqlite.sha256`；`bonds` 表行数在 `20～30` 之间、与 `golden_manifest.json` 债券列表 100% 一致，且严格包含 §1.1 全部 10 只必选核心验收券 + 10～20 只均衡扩展券；全表无 `NaN`/`Infinity`。
  3. `test_golden_fixture_special_cases()`：
     - `240531.SH` 在 `historical_outstanding` 所有行 `is_approx == 1` 且 `source_label == 'DM发行规模近似'`；
     - `232680045.IB` 在 `wind_interbank_daily` 存在 `>= 2` 行 `fetch_status == 'NO_TRADE'` 且三数值列全 `None`；
     - `232480007.IB` 存在 `>= 15` 个连续交易日有 `dm_valuations` 但无 `wind_interbank_daily` 记录；
     - `curve_registry` 非空且 `benchmark_curves` 覆盖样本起止区间。
  4. `test_verify_only_cli_and_cold_start_bootstrap(tmp_path)`：
     - 子进程运行 `python scripts/build_golden_fixture.py --verify-only` 退出码 `== 0`；
     - 对空 `data_dir` 调用 `bootstrap_cold_start(tmp_path)`，断言原子拷贝 `golden_observatory.sqlite` 生成 `observatory_v2.sqlite`、通过 `PRAGMA quick_check` 与 `PRAGMA user_version == 2` / `schema_meta['schema_version'] == '2'` 版本校验，且无残留 `.tmp` 文件；若目标库已存在则幂等跳过不覆盖。
  5. `test_stress_generator_creates_50k_bonds(tmp_path)`：调用 `gen_stress_catalog.py --count 50000 --seed 20261206`，断言 `bonds` 总行数 `== 50000`（完整保留全部 20～30 只黄金样本），且 `dm_exchange_daily` + `wind_interbank_daily` 合计 `>= 1,000,000` 行。
- **预期红灯**：运行 `pytest tests/backend/test_golden_fixture.py` 报 `ModuleNotFoundError`（缺少 `backend.app.db.bootstrap` 或 `scripts/gen_stress_catalog.py`）。

#### 2. Green（具体实现步骤）
1. **固化 `scripts/build_golden_fixture.py --verify-only` 校验入口（不再依赖仓库外 `/path/to/release-4a1c7fc6` 现场构建）**：
   - 基于 Git 基线（commit `21a3a4d`）已提交的 `backend/resources/golden_observatory.sqlite`、`.sha256`、`golden_manifest.json` 与 `backend/resources/fallback_calendar.json`，确保 `scripts/build_golden_fixture.py` 支持 `--verify-only` 模式（默认直接指向仓库 `backend/resources/` 下的四份基线文件）。
   - `--verify-only` 逐项校验：① `.sqlite` 二进制 SHA-256 严格匹配 `.sha256`；② `bonds` 行数为 `20～30`、完整包含 10 只必选核心券与 `golden_manifest.json` 列表一致；③ 3 项边界注入（`240531.SH` `is_approx=1`、`232680045.IB` `NO_TRADE >= 2`、`232480007.IB` 连续 Wind 缺失 `>= 15` 交易日）与 `NaN`/`Infinity` 零残留；④ `fallback_calendar.json` 新字典格式合法且覆盖 `IB`/`SH`/`SZ`/`BJ` 至 `2027-12-31`。
2. **新建 `scripts/gen_stress_catalog.py`**：
   - 核心函数：`generate_stress_db(base_db: Path, out_db: Path, count: int = 50000, seed: int = 20261206) -> dict`。
   - 复制 `golden_observatory.sqlite` 到 `.tmp/stress_50k.sqlite`，动态读取基线券数 `base_count`（20～30），利用 `random.Random(seed)` 批量生成剩余 `count - base_count` 只合成券（跨 `IB`/`SH`/`SZ`、2,000 家合成发行人、0.2～10 年剩余期限）及最近 60 个交易日轻量化量价行（批量 `executemany`，单事务完成耗时 < 15s）。
3. **新建 `backend/app/db/bootstrap.py`（冷启动初始化）**：
   - `bootstrap_cold_start(data_dir: Path | None = None) -> Path`：定位目标 `observatory_v2.sqlite`；若不存在，则直接从 `resolve_resource_path("golden_observatory.sqlite")` 原子拷贝至 `observatory_v2.sqlite.tmp`，执行 `PRAGMA quick_check` 并校验 `PRAGMA user_version == 2` 与 `schema_meta['schema_version'] == '2'`（不匹配抛 `SchemaVersionMismatchError`），校验通过后 `os.replace` 落盘；同时确认 `resolve_resource_path("fallback_calendar.json")` 可读。若目标库已存在，仅执行版本与完整性校验不覆盖用户数据。
4. **修改 `.gitignore`**：追加 `.tmp/`、`*stress*.sqlite*`。

#### 3. Refactor & Verify（绿灯验证）
```bash
python3 scripts/build_golden_fixture.py --verify-only
pytest tests/backend/test_golden_fixture.py -v
python3 scripts/gen_stress_catalog.py --base backend/resources/golden_observatory.sqlite --out .tmp/stress_50k.sqlite --count 50000 --seed 20261206
```
- **预期输出**：`--verify-only` 输出 `OK: golden fixture & fallback_calendar verified`；`pytest` `5 passed`；`.tmp/stress_50k.sqlite` 在 15 秒内生成完毕。

#### 4. 验收条件（对照 Spec G1/R1.1, G2/R2.2-R2.3, G5/R5.1）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 已入库黄金样本（commit `21a3a4d`）覆盖 20～30 只真实债券（10 只核心验收券 + 3 项边界注入 + 10～20 只均衡扩展券），开发与 CI 零外部路径依赖直接通过 `--verify-only` 验签；冷启动原子拷贝并校验数据库版本；5 万券压测库隔离在 `.tmp/` 不污染仓库。 | 1. `python3 scripts/build_golden_fixture.py --verify-only` 退出码 = `0`，`.sqlite` 实际 SHA-256 与 `.sha256` 100% 一致；<br>2. `bonds` 行数 `20 <= N <= 30` 且与 `golden_manifest.json` 一致，包含全部 10 只核心券：`240531.SH` `is_approx=1` 占比 = `100%`，`232680045.IB` `NO_TRADE` 行数 `>= 2`，`232480007.IB` 缺失 Wind 连续交易日数 `>= 15`；<br>3. `fallback_calendar.json` 覆盖 `2019-01-01`～`2027-12-31`，市场数 = `4`（`IB`/`SH`/`SZ`/`BJ`）；<br>4. `bootstrap_cold_start()` 落盘后 `user_version == 2`、残留 `.tmp` 数 = `0`；<br>5. `.tmp/stress_50k.sqlite` `bonds` 行数 `== 50000`，`git status` 中压测文件数 = `0`。 |

---

### Task 1.3 · FastAPI 骨架 + Origin/Token 防 CSRF 中间件 + 债券篮分页检索与 9 表只读/删除路由

- **前置依赖**：`Task 1.1`、`Task 1.2`
- **对应需求**：`G2(R2.1/R2.2/R2.3)`、`G4(R4.1)`、`G5(R5.2)`（本地防跨站 CSRF）

#### 1. Red（先写失败测试）
- **新建测试文件**：
  - `tests/backend/test_api_security.py`
  - `tests/backend/test_api_observatory.py`
  - `tests/backend/test_api_dataset.py`
- **核心测试函数与失败断言**：
  1. `test_health_open_without_token()`：`GET /api/health` 返回 `200`，JSON 含 `status=="ok"`, `schema_version==2`, `20 <= bond_count <= 30`（与 `golden_manifest.json` 一致）, `calendar_end=="2027-12-31"`。
  2. `test_csrf_rejects_bad_origin_and_missing_token()`：
     - `POST /api/observatory/basket/query` 缺失 `X-Local-Token` → `403`；
     - 携带错误 `X-Local-Token` → `403`；
     - 携带正确 Token 但 `Origin: https://evil.example.com` → `403`；
     - 携带正确 Token + `Origin: tauri://localhost` → `200`。
  3. `test_basket_query_filter_sort_pagination()`：按 `market="SZ"`、`search="万科"`、`sort_metric="face"`、`page=1, page_size=50` 查询黄金库，断言返回结构含 `total, page, page_size, items, facets`，每条 item 含 `liquidity{faceWan,tradeDays,turnoverPct}` 与 `coverage{hasApproxOutstanding,missingWindInterbankDays,noTradeDays}`。
  4. `test_selection_coverage_alerts_exact_semantics()`：
     - 选 `["240531.SH"]` → `coverageAlerts.approxOutstanding` 包含 `240531.SH`，`missingWindInterbank == []`；
     - 选 `["232480007.IB"]` → `coverageAlerts.missingWindInterbank[0].missingDays >= 15`；
     - 单选 `["232680045.IB"]`（含 `NO_TRADE` 日）→ `coverageAlerts.approxOutstanding == []` 且 `coverageAlerts.missingWindInterbank == []`。
  5. `test_basket_query_stress_50k_latency()`：挂载 `.tmp/stress_50k.sqlite`，连续执行 20 次带关键词/市场筛选与活跃度排序分页（`page_size=50`），断言 **P95 延迟 `< 100ms`**。
  6. `test_dataset_9_tables_and_whitelist()`：`GET /api/dataset/bonds/149975.SZ/{table}` 遍历 6 张债券相关表返回 `200`；传入非法表名 `import_plans` 或 `sqlite_master` 返回 `400`。
  7. `test_dataset_delete_bond_and_date_range()`：
     - `POST /api/dataset/delete` (`mode="date_range"`) 仅删除 `102682614.IB` 指定日期段子表行，保留 `bonds` 主表与其他日期数据；
     - `POST /api/dataset/delete` (`mode="bond"`) 彻底级联删除 `102682614.IB` 及其全部子表行。
  8. `test_shutdown_checkpoints_wal_and_invokes_injected_callback()`：向 `create_app(..., on_shutdown=mock_cb)` 注入 mock 回调，携带合法 `X-Local-Token` 调用 `POST /api/shutdown`，断言返回 `200 {"status":"shutting_down"}`、执行了 `PRAGMA wal_checkpoint(TRUNCATE)` 且异步触发 `mock_cb`（完全不依赖 Task 1.8 的 `sidecar_entry.py`）。
- **预期红灯**：运行 `pytest tests/backend/test_api_*.py` 报 `ModuleNotFoundError: No module named 'backend.app.main'`。

#### 2. Green（具体实现步骤）
1. **新建 `backend/app/security.py`**：
   - `ALLOWED_ORIGINS_REGEX = re.compile(r"^(tauri://localhost|https?://tauri\.localhost|http://(127\.0\.0\.1|localhost)(:\d+)?)$")`
   - `LocalSecurityMiddleware(BaseHTTPMiddleware)`：放行 `GET /api/health` 与白名单 `OPTIONS` 预检；校验 `Origin`（若存在则必须匹配正则，否则返回 `403`）；使用 `hmac.compare_digest(header_token, expected_token)` 校验 `X-Local-Token`，失败返回 `403 {"detail":"Forbidden: invalid local token or origin"}`。
2. **新建 `backend/app/main.py`**：
   - `create_app(db_path: Path | None = None, local_token: str | None = None, on_shutdown: Callable[[], None] | None = None) -> FastAPI`：通过依赖注入接收退出回调 `on_shutdown`（彻底解除与 Task 1.8 的 DAG 倒挂：Task 1.3 单测注入 mock 回调，Task 1.8 `sidecar_entry.py` 注入真实 `uvicorn.Server.should_exit = True`）；挂载 `LocalSecurityMiddleware` 与严格 CORS、注册 `system`/`observatory`/`dataset` 路由。
3. **新建 `backend/app/routers/system.py`**：
   - `GET /api/health` → `{"status":"ok","schema_version":2,"db_path":str,"bond_count":int,"calendar_end":str}`
   - `GET /api/settings/status` → 返回库路径、文件体积（bytes）、12 表行数统计、日历截止日、Schema 版本。
   - `POST /api/shutdown` → 执行 `PRAGMA wal_checkpoint(TRUNCATE)` 后通过 `BackgroundTasks` / `loop.call_later` 异步触发注入的 `on_shutdown()`（若不为 `None`），返回 `{"status":"shutting_down"}`。
4. **新建 `backend/app/services/observatory_query.py` 与 `backend/app/routers/observatory.py`**：
   - **既有逻辑复用原则**：凡涉及行权余额计算与字段归一化之处，统一直接导入复用仓库既有 `workflow/exercise_balance.py` 与 `workflow/normalize.py`，严禁在 `backend/app/` 中重复造轮子。
   - `GET /api/observatory/meta`：返回 `defaultIds`（黄金样本默认篮或按活跃度前 4 只）、`calendarBounds`、`curveFamilies`、`facets`。
   - `GET /api/observatory/issuers?q=&limit=30`：发行人异步联想，避免 5 万券场景一次下发数千家发行人。
   - `POST /api/observatory/basket/query`：纯 SQL 聚合分页（`LIMIT :page_size OFFSET :offset`）；按 `sort_start`～`sort_end` 在子查询中利用 `idx_wind_ib_date_status`（`WHERE fetch_status='OK'`）与 `idx_dm_ex_date_bond` 聚合活跃度后 `LEFT JOIN bonds`，严禁 Python 内存全表扫描。
   - `POST /api/observatory/selection`：返回统一异步契约 `{observations, quantities, curveNodes, curveTenors, calendar, closedCalendar, sourceRows, coverageAlerts}`；`details=false` 时不查 `dm_trades` 原始逐笔。
   - `GET /api/observatory/trades?bond_code=&start=&end=&page=1&page_size=100`：按单券与日期区间分页查询 `dm_trades` 逐笔成交，支撑前端 `ObservatoryAdapter.getTradesPage()` 统一契约。
   - `coverageAlerts` 计算铁律：仅统计 `market='IB'` 且选定区间内 `EXISTS (dm_valuations)` 且 `NOT EXISTS (wind_interbank_daily)` 的日期；`wind_interbank_daily` 中 `OK` 与 `NO_TRADE` 均视为已覆盖。
5. **新建 `backend/app/routers/dataset.py`**：
   - `GET /api/dataset/bonds?q=&market=&coverage=&page=1&page_size=50`
   - `GET /api/dataset/bonds/{bond_code}/{table}?start=&end=&page=1&page_size=100`（白名单：`bonds`, `dm_valuations`, `dm_trades`, `wind_interbank_daily`, `dm_exchange_daily`, `historical_outstanding`；另提供 `GET /api/dataset/public/{table}` 只读查看 `market_calendar`, `curve_registry`, `benchmark_curves`，凑齐 9 张业务表分离检视）
   - `GET /api/dataset/bonds/{bond_code}/export.csv?table=&start=&end=`（带公式注入转义）
   - `POST /api/dataset/delete`：入参 `{"bond_codes":[...],"mode":"bond"|"date_range","start":str|None,"end":str|None}`，单事务执行并返回各表删除行数。

#### 3. Refactor & Verify（绿灯验证）
```bash
pytest tests/backend/test_api_security.py tests/backend/test_api_observatory.py tests/backend/test_api_dataset.py -v
BOND_OBS_STRESS_DB=.tmp/stress_50k.sqlite pytest tests/backend/test_api_observatory.py -k stress_50k -v
```
- **预期输出**：全部安全、功能与压测用例通过，50k 压测打印 `P95 < 100.0ms`，退出码 `0`。

#### 4. 验收条件（对照 Spec G2/R2.1-R2.3, G4/R4.1, G5/R5.2）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 本地 API 拒绝任何外部网页跨站调用与无 Token 访问；债券篮在 5 万券下由数据库直接筛选排序分页；选券走势兼容既有看板数据结构且准确计算双口径提示；9 张业务表均可分离检视与按券/按区间精准删除。 | 1. 缺 Token / 错 Token / 外部 `Origin` 请求返回 HTTP `403`（100% 拦截）；<br>2. 50,000 券压测 `POST /api/observatory/basket/query`（50 条/页）**P95 延迟 `< 100ms`**；<br>3. `selection` 对 `232680045.IB` 返回 `missingWindInterbank == []`，对 `232480007.IB` 返回 `missingDays >= 15`，对 `240531.SH` 返回 `approxOutstanding` 长度 `== 1`；<br>4. 非白名单表名请求返回 HTTP `400`；<br>5. `mode="date_range"` 删除后 `bonds` 行数不变且区间外数据 0 丢失；`mode="bond"` 删除后主表与子表残留行数 = `0`；<br>6. `POST /api/shutdown` 触发 `PRAGMA wal_checkpoint(TRUNCATE)` 与注入的 `on_shutdown` 回调（单测 mock 命中率 = `100%`，零反向依赖 Task 1.8）。 |

---

### Task 1.4 · `.xlsx` / `.sqlite` 双格式本地数据包校验导入导出引擎及对应 API 路由

- **前置依赖**：`Task 1.1`、`Task 1.2`、`Task 1.3`
- **对应需求**：`G4(R4.2)`（双格式数据包流转、新券最低完整性校验、旧券差量追加、同键冲突仅展示前 50 条且不覆盖本地值）

#### 1. Red（先写失败测试）
- **新建测试文件**：`tests/backend/test_package_io.py`
- **核心测试函数与失败断言**：
  1. `test_roundtrip_sqlite_package_exact_restore(tmp_path)`：从黄金库导出 `.sqlite` 包 → 导入空库 → 对比 9 张业务表全部行数与字段值 100% 一致，且包内不含 3 张运行表。
  2. `test_roundtrip_xlsx_package_with_formula_escape(tmp_path)`：含以 `=SUM(A1)` / `+86` 开头的文本字段导出 `.xlsx` 时自动加单引号 `'` 转义；导回新库时透明还原原值，行数 100% 一致。
  3. `test_import_new_bond_missing_dm_is_blocked(tmp_path)`：构造新券仅有 `bonds` 行（无 `dm_valuations` 且无 `dm_trades`）的 `.xlsx`/`.sqlite` 包，`preview` 返回 `blocked_new_bonds` 包含该券与明确原因，`commit` 后 `bonds` 不含该券。
  4. `test_import_new_bond_with_dm_without_wind_succeeds(tmp_path)`：构造新券含 `bonds` + `dm_valuations` 但完全无 `wind_interbank_daily` / `historical_outstanding`，`preview` 通过，`commit` 后成功入库。
  5. `test_import_existing_bond_appends_missing_dates_only(tmp_path)`：旧券 `102682614.IB` 导入包含 5 个新增交易日的包，`commit` 后仅追加该 5 行。
  6. `test_import_68_conflicts_truncated_to_50_and_no_overwrite(tmp_path)`：对已有券构造 **68 处**同主键数值差异（超出 `1e-6` 容差），断言：
     - `POST /api/packages/preview` 返回 `total_conflicts == 68`、`len(conflicts_preview) == 50`、`truncated == True`；
     - `POST /api/packages/commit` 执行后，本地库原 68 处数值 **100% 保持原值未被覆盖**。
  7. `test_import_rejects_oversize_and_bad_magic(tmp_path)`：伪造非 SQLite 魔数文件或超过上限（`.xlsx > 50MB` / `.sqlite > 500MB`）或错误 `schema_version`，返回 HTTP `400` / `413`。
- **预期红灯**：运行 `pytest tests/backend/test_package_io.py` 报 `ModuleNotFoundError: No module named 'backend.app.services.package_io'`。

#### 2. Green（具体实现步骤）
1. **新建 `backend/app/services/package_io.py`**：
   - `export_package(db_path: Path, fmt: Literal["sqlite","xlsx"], bond_codes: list[str] | None, include_public: bool, out_path: Path) -> Path`：
     - `.sqlite`：仅建 9 张业务表 + `schema_meta`（写 `package_format='bond_observatory_pkg'`, `schema_version='2'`），不建 3 张运行表。
     - `.xlsx`：按白名单 Sheet 名（`schema_meta`, `bonds`, `dm_valuations`, `dm_trades`, `wind_interbank_daily`, `dm_exchange_daily`, `historical_outstanding`，可选 3 张公共表）流式写出，首字符匹配 `^[=+\-@\t\r]` 的字符串前置 `'` 转义。
   - `preview_package(db_path: Path, upload_path: Path, fmt: Literal["sqlite","xlsx"]) -> PackagePreviewResult`：
     - `.sqlite` 校验魔数 `b"SQLite format 3\x00"`，以只读 URI（`file:{path}?mode=ro`）打开执行 `PRAGMA quick_check` 与 `schema_version == '2'` 校验；
     - `.xlsx` 用 `openpyxl.load_workbook(..., read_only=True, data_only=True)` 校验白名单 Sheet 与列名并剥离转义前缀 `'`；
     - 新券校验：必填 `bond_code/short_name/issuer/market` 且 `dm_valuations + dm_trades >= 1`，Wind 允许为 0；不满足入 `blocked_new_bonds`；
     - 旧券比对：按各表主键逐行比对，缺失主键入 `appendable_rows`，同主键且数值差 `> 1e-6` 入 `conflicts`，返回 `total_conflicts: int`、`conflicts_preview: list[ConflictItem]`（硬截断 `[:50]`）、`truncated: bool`、`preview_token: str`（TTL 15 分钟缓存于受控临时目录）。
   - `commit_package(db_path: Path, preview_token: str) -> CommitSummary`：单事务内仅对通过校验的新券与旧券差量行执行 `INSERT OR IGNORE`，冲突行 100% 跳过，提交后清理临时文件。
2. **新建 `backend/app/routers/packages.py` 并注册至 `backend/app/main.py`**：
   - `POST /api/packages/export`（`{"format":"sqlite"|"xlsx","bond_codes":[...],"include_public":true}` → `FileResponse`）
   - `POST /api/packages/preview`（`multipart/form-data` 上传文件 → 返回预检 JSON）
   - `POST /api/packages/commit`（`{"preview_token":"..."}` → 返回入库统计 JSON）

#### 3. Refactor & Verify（绿灯验证）
```bash
pytest tests/backend/test_package_io.py -v
```
- **预期输出**：`7 passed`，退出码 `0`。

#### 4. 验收条件（对照 Spec G4/R4.2）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 同事间可通过 `.xlsx`（肉眼核对）与 `.sqlite`（批量高速）双向共享本地数据；新券缺少 DM 核心数据时清晰报错拦截，缺 Wind 放行；旧券仅追加缺失数据，同键数值冲突只展示对比不覆盖本地值。 | 1. `.xlsx` 与 `.sqlite` 导出再导入新库 9 表行数差异 = `0`；<br>2. 新券缺 DM 估值/逐笔拦截率 = `100%`，有 DM 缺 Wind 放行率 = `100%`；<br>3. 68 处同键冲突时 `total_conflicts == 68`、`len(conflicts_preview) == 50`、`truncated == True`，`commit` 后本地库原值修改数 = `0`；<br>4. 损坏魔数或错误版本返回 HTTP `400`，超限文件返回 HTTP `413`；<br>5. `.xlsx` 导出含 `=`/`+` 前缀单元格防注入转义率 = `100%`。 |

---

### Task 1.5 · 前端彻底去壳与废除旧门禁 + 统一异步适配器契约 + 双物理入口 + 双皮肤底座 + 桌面端 4 项导航外壳

- **前置依赖**：无（可与 `Task 1.1`～`1.4` 完全并行；真实接口联调时依赖 `Task 1.3`）
- **对应需求**：`G1(R1.2)`（去第三方外框与旧保护门禁、双皮肤底座、桌面端 4 项极简导航含预留槽位、云端无左侧栏）、`G2(R2.1/R2.2)`（统一异步适配器契约）、`G5(R5.2)`（双产物物理隔离、未解锁零管理员元素）

#### 1. Red（先写失败测试）
- **新建测试文件**：
  - `site/app/tests/theme-and-shell.test.mjs`（`node --test`）
  - `site/app/tests/adapter-contract.test.mjs`（统一 `ObservatoryAdapter` 契约校验，覆盖 `localApiAdapter` 与 `cloudPlaceholderAdapter`）
  - `site/app/tests/build-isolation.test.mjs`（构建产物静态审计测试）
- **核心测试函数与失败断言**：
  1. `test_theme_provider_default_and_persistence()`：默认主题为 `claude-paper`；调用 `setTheme('codex-crisp')` 后 `document.documentElement.dataset.theme === 'codex-crisp'` 且 `localStorage.getItem('bo_theme') === 'codex-crisp'`；非法值回退 `claude-paper`。
  2. `test_desktop_shell_has_exact_4_nav_items_extra_slot_zero_dom_when_null()`：默认不传 `extraNavSlot` 渲染 `<DesktopShell />`，断言左侧导航恰好 4 项（`分析看板`、`数据导入`、`数据集浏览器`、`设置`），DOM 中零额外槽位节点、不存在快捷命令框（`⌘K` / `Ctrl+K`）、不存在“管理员”/`云端发布控制台` 关键字、不存在任何 T4 线稿产物（`.sim-bar` / `.tier`）；传入 `extraNavSlot` 时可正常挂载于导航区。
  3. `test_cloud_shell_has_no_sidebar_and_uses_placeholder_adapter()`：渲染 `<CloudShell adapter={cloudPlaceholderAdapter} />`，断言无左侧栏 `<aside>`，仅渲染顶栏皮肤切换与 `<DashboardContent adapter={...} />`。
  4. `test_observatory_adapter_contract_completeness()`：校验 `localApiAdapter` 与 `cloudPlaceholderAdapter` 均完整实现统一异步接口 `getMeta()`、`queryBasket()`、`listIssuers()`、`getSelection()`、`getTradesPage()` 且全部返回 `Promise`。
  5. `test_workspace_state_no_hardcoded_default_ids()`：同步更新 `src/content/shared/observatory/workspaceState.test.mjs`，断言调用 `createSharedState({ bounds })` 不传 `ids` 时默认 `ids` 为 `[]`，`DashboardContent.jsx` 与 `workspaceState.js` 零引用 `DEFAULT_IDS`/`PREVIEW_IDS`。
  6. `test_dist_bundles_zero_third_party_and_cloud_isolation()`：扫描 `dist-local/` 与 `dist-cloud/`，断言零命中 `chatgpt|DataAppShell|useDataApp|data-app-snapshot-sha256`；扫描 `dist-cloud/` 额外断言零命中 `数据集浏览器|云端发布控制台|管理员|import_plans|localApiAdapter`。
- **预期红灯**：运行 `cd site/app && npm test` 报缺失 `ThemeProvider` / `DesktopShell` / `CloudShell` / `cloudPlaceholderAdapter` 或既有 `observatory/*.test.mjs` / `grep` 失败。

#### 2. Green（具体实现步骤）
1. **废除旧保护门禁并彻底删除旧壳与第三方标识文件（P0-2）**：
   - 明确删除旧受保护运行时门禁与摘要文件：`site/app/scripts/verify-protected-runtime.mjs`、`site/app/scripts/authorize-protected-change.mjs`、`site/app/scripts/protected-file-digest.mjs` 与 `site/app/protected-runtime.json`。
   - 彻底删除旧壳与第三方标识文件：`site/app/src/DataAppShell.jsx`、`DataAppRuntime.jsx`、`DataAppContext.jsx`、`data-app-public.jsx`、`prebuilt-runtime-entry.jsx`、`use-data-app.js`、`data-app-*.js`、`components/DataApp*.jsx`、`components/DataComponent.jsx`、`components/icons/dashboard-icon-chatgpt.svg` 及仅被旧壳引用的 Lexical/Handoff/PublishReview 文件。
2. **清理 `site/app/package.json`、修复既有单测漏跑（P0-4）并重写 `site/app/vite.config.js`（P0-2）**：
   - 清理 `site/app/package.json` 中的 `prebuild`、`verify:runtime`、`integrity:*` 脚本，移除 `vite-plugin-singlefile`、`@lexical/*`、`lexical`、`recharts` 依赖。
   - **修复既有单测漏跑**：将 `site/app/package.json` 的 `test` 脚本改为 `"node --test tests/*.test.mjs src/content/shared/observatory/*.test.mjs"`（一次性覆盖新增单测及全部 12 个既有 `observatory` 单测）。
   - 新增 `"build:local": "BUILD_TARGET=local vite build"` 与 `"build:cloud": "BUILD_TARGET=cloud vite build"`。
   - **重写 `site/app/vite.config.js`**：彻底移除 `viteSingleFile()` 与 `snapshotIntegrityPlugin`，改为按 `process.env.BUILD_TARGET`（`local` | `cloud`）切换 Rollup 入口（`index.local.html` / `index.cloud.html`）与输出目录（`dist-local` / `dist-cloud`），确保两套构建产物物理隔离。
3. **冻结全端统一异步适配器契约（P0-1）与新建双端适配器（P0-3）**：
   - 新建 `site/app/src/adapters/observatoryAdapter.js`：以 JSDoc + 运行时断言函数 `assertObservatoryAdapter(adapter)` 冻结全端统一 `ObservatoryAdapter` 异步接口：
     - `getMeta()` → `{ defaultIds, calendarBounds, curveFamilies, facets }`
     - `queryBasket(params)` → `{ total, page, page_size, items, facets }`
     - `listIssuers(q, limit)` → `[{ issuer, bondCount }]`
     - `getSelection(params)` → `{ observations, quantities, curveNodes, curveTenors, calendar, closedCalendar, sourceRows, coverageAlerts }`
     - `getTradesPage(params)` → `{ total, page, page_size, items }`（**将 `getTradesPage` 下沉到阶段一桌面端同步实现**，对齐阶段三云端分页契约）
   - 新建 `site/app/src/adapters/localApiAdapter.js`：完整实现 `ObservatoryAdapter` 全部 5 个异步方法（其中 `getTradesPage` 对接 `GET /api/observatory/trades`）及数据集浏览器、数据包、系统状态 API；自动识别 Tauri `invoke('get_backend_config')` 或开发环境变量，所有请求注入 `X-Local-Token`。
   - 新建极简只读 `site/app/src/adapters/cloudPlaceholderAdapter.js`（P0-3）：完整实现 `ObservatoryAdapter` 全部 5 个方法签名（返回合法空只读结构，不引入任何本地/管理/Supabase 依赖），供阶段一 `main.cloud.jsx` 与 `CloudShell.jsx` 顺利构建并通过 `dist-cloud/` 物理隔离扫描（阶段三 Task 3.4 替换为 `supabaseCloudAdapter.js`）。
4. **解除 `DashboardContent.jsx` / `Observatory.jsx` / `workspaceState.js` 对旧壳与硬编码券的耦合（P0-1 / P0-4）**：
   - `site/app/src/content/dashboard/DashboardContent.jsx`：移除 `LegacyDashboardContent`、`useDataApp()` 及第 8 行（`DashboardContent.jsx:8`）对 `DEFAULT_IDS`/`PREVIEW_IDS` 的引用，改为 `export default function DashboardContent({ adapter })` 由外部显式注入 `adapter`。
   - `Observatory.jsx`：移除 `DataComponent` / `useDataApp`；将 `componentActions?.onOpen(...)` 改为原生轻量 `<SourceDrawer open={...} rows={...} onClose={...} />`；将 `<DataComponent>` 替换为 `<ObservatoryFrame loading={current.loading} error={current.error} onRetry={...}>`（严格保留 `ResizeObserver` 对 `current.loading`/`current.error` 的依赖及 `data-reviewed-rows` 属性）。
   - `workspaceState.js` 与 `workspaceState.test.mjs`：删除硬编码 `DEFAULT_IDS`/`PREVIEW_IDS`，由 `adapter.getMeta().defaultIds` 动态注入，`createSharedState` 默认 `ids = []`，同步更新 `workspaceState.test.mjs` 全部断言。
5. **新建双皮肤主题底座与双物理入口外壳（含 P1-2 预留管理员槽位）**：
   - `site/app/src/styles/themes.css`：严格按线稿 T1 声明 `[data-theme="claude-paper"]` 与 `[data-theme="codex-crisp"]` 全部语义变量（含 `--bg-base`, `--glass-sidebar`, `--terracotta`, `--slate`, `--blur`, `--chart-axis`, `--chart-grid`, `--chart-guide`, `--chart-tooltip-bg`, 8 色图表色板 `--chart-1`～`--chart-8`, 告警色 `--alert-warn-bg` / `--alert-warn-border` / `--alert-warn-text` / `--alert-info-bg` / `--alert-info-text`）及 `.mono` / `.num` 等宽数字类。
   - `site/app/src/styles/ThemeProvider.jsx`：导出 `ThemeProvider` 与 `useTheme()`（`{ theme, setTheme, toggleTheme }`），配合 HTML 首屏防闪烁 `<script>` 同步 `localStorage['bo_theme']` 与 `document.documentElement.dataset.theme`。
   - `site/app/index.local.html` + `site/app/src/main.local.jsx` + `site/app/src/shell/DesktopShell.jsx`：
     - 左侧固定 4 项主导航（`分析看板`、`数据导入`、`数据集浏览器`、`设置`）+ 底部双皮肤切换与本地库状态胶囊；`数据导入` 路由挂阶段一清晰占位页 `ImportPlaceholderPage.jsx`（不伪造假进度）；
     - **P1-2 预留管理员槽位**：`DesktopShell` 接收可选 Prop `extraNavSlot = null`（默认不传时零 DOM、零“管理员”关键字，满足阶段一安全隔离单测；阶段三解锁后通过此槽位注入云端发布控制台入口）；向 `<DashboardContent adapter={localApiAdapter} />` 注入本地适配器。
   - `site/app/index.cloud.html` + `site/app/src/main.cloud.jsx` + `site/app/src/shell/CloudShell.jsx`：无左侧栏，极简顶栏 + 双皮肤切换 + 直出 `<DashboardContent adapter={cloudPlaceholderAdapter} />`。

#### 3. Refactor & Verify（绿灯验证）
```bash
cd site/app
npm test
npm run build:local
npm run build:cloud
! grep -rnE "chatgpt|DataAppShell|useDataApp|data-app-snapshot-sha256" dist-local/ dist-cloud/
! grep -rnE "数据集浏览器|云端发布控制台|管理员|import_plans|localApiAdapter" dist-cloud/
```
- **预期输出**：`npm test` 覆盖 `tests/*.test.mjs` 与全部 12 个 `src/content/shared/observatory/*.test.mjs` 且全绿；`dist-local/` 与 `dist-cloud/` 均成功构建；两条 `grep` 命中数均为 `0`。

#### 4. 验收条件（对照 Spec G1/R1.2, G2/R2.1-R2.2, G5/R5.2）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 彻底废除旧受保护运行时脚本与 `viteSingleFile()`，清除 ChatGPT/OpenAI 第三方外壳与标识；冻结全端统一异步适配器契约（含 `getTradesPage`）并以云端占位适配器跑通 `dist-cloud/` 物理隔离；双皮肤 `claude-paper` ↔ `codex-crisp` 底座完备；桌面端左侧克制呈现 4 项主导航且 `extraNavSlot` 默认零 DOM/零管理员关键字；云端版打开即看板无左侧栏；既有 12 个 `observatory` 单测全部纳入 `npm test` 并全绿。 | 1. 旧门禁 4 个文件删除率 = `100%`，`vite.config.js` 中 `viteSingleFile\|snapshotIntegrityPlugin` 命中数 = `0`；<br>2. `dist-local/` 与 `dist-cloud/` 对 `chatgpt\|DataAppShell\|useDataApp\|data-app-snapshot-sha256` 的 `grep` 残留数 = `0`；<br>3. `dist-cloud/` 对 `数据集浏览器\|云端发布控制台\|管理员\|import_plans\|localApiAdapter` 的 `grep` 残留数 = `0`；<br>4. `<DesktopShell />` 默认主导航项数 `== 4`（`extraNavSlot=null` 时零额外节点），`<CloudShell />` `<aside>` 数量 `== 0`；<br>5. `localApiAdapter` 与 `cloudPlaceholderAdapter` 均通过 5 方法 `ObservatoryAdapter` 契约校验（100%）；<br>6. `npm test` 实际执行包含全部 `12` 个既有 `observatory/*.test.mjs` 及新增单测，通过率 = `100%`。 |

---

### Task 1.6 · 分析看板全面迁入统一异步适配器 + 后端分页与虚拟滚动 + 全量零硬编码色值双皮肤 + 双口径提示条

- **前置依赖**：`Task 1.3`、`Task 1.5`
- **对应需求**：`G1(R1.2)`（全量零硬编码色值、双皮肤含原生 SVG 与导出 SVG）、`G2(R2.1/R2.2/R2.3)`（统一异步适配器改造、2～7 万券流畅度、按需分页加载、双口径提示条）

#### 1. Red（先写失败测试）
- **新建测试文件**：
  - `site/app/tests/observatory-perf-and-banner.test.mjs`（组件、适配器调用契约与硬编码色值静态门禁单测）
  - `tests/e2e/phase1-observatory.spec.mjs`（Playwright 端到端测试）
- **核心测试函数与失败断言**：
  1. `test_observatory_components_use_unified_async_adapter_only()`：使用仅暴露 `ObservatoryAdapter` 5 方法（无 `loadSelection` / `catalog` / `families` / `curveCoverage` 属性）的严格 Mock 适配器挂载 `Observatory` / `PublicConfig` / `ComparePanel` / `ChipsPanel`，断言全部正常渲染，展开逐笔明细时精确调用 `adapter.getTradesPage(...)`。
  2. `test_zero_hardcoded_hex_colors_under_src_content()`：静态扫描 `site/app/src/content/` 全部文件，断言正则 `#([0-9a-fA-F]{3,8})` 命中数为 `0`，且重复样式文件 `site/app/src/content/dashboard/observatory.css` 不再存在。
  3. `test_coverage_banner_tri_state_rendering()`：
     - `coverageAlerts` 全空 → 不渲染 DOM 节点；
     - 含 `approxOutstanding: [{bondCode:'240531.SH'}]` → 渲染“DM 发行规模近似存量”提示；
     - 含 `missingWindInterbank: [{bondCode:'232480007.IB', missingDays:15}]` → 渲染“缺失 Wind 银行间日量价”提示；
     - 仅选 `232680045.IB`（后端返回空 alerts）→ 严禁渲染任何告警。
  4. `test_readout_lookup_is_o1_map()`：10,000 行日度数据调用 `buildReadoutIndex(lanes)` 后执行 1,000 次日期查找，总耗时 `< 5ms`。
  5. `test_svg_export_resolves_css_vars_for_both_themes()`：分别在 `claude-paper` 与 `codex-crisp` 皮肤下调用 `serializeSvgWithComputedTheme(svgEl)`，断言输出 SVG 字符串中不含未解析的 `var(--`，且包含当前皮肤实际色值。
  6. `test_e2e_observatory_50k_pagination_and_dual_theme()`（Playwright）：
     - 挂载 5 万券库打开看板，`BondPicker` 每次仅请求 50 条且 DOM 列表项受虚拟滚动约束（可见区 DOM 行数 `<= 25`）；
     - 输入搜索词 250ms 防抖触发 `POST /api/observatory/basket/query`，翻页切换流畅（主线程单次长任务 `< 50ms`）；
     - 切换 `claude-paper` ↔ `codex-crisp`，校验 `Plots.jsx` 网格/坐标轴与 `ChipsPanel.jsx` 筹码柱实时变色，无硬编码色值。
- **预期红灯**：运行单测与 Playwright 脚本因组件仍调用旧 `adapter.loadSelection` / `adapter.catalog`、`CoverageBanner` 缺失、`src/content/` 存在硬编码 `#...` 色值与第二份 `observatory.css` 而失败。

#### 2. Green（具体实现步骤）
1. **改造 `site/app/src/content/shared/observatory/BondPicker.jsx`**：
   - 改为完全驱动于 `adapter.queryBasket({ search, market, issuer, category, bond_type, coverage_filter, tenor_date, tenor_min, tenor_max, exclude_ids, sort_metric, sort_start, sort_end, sort_dir, page, page_size: 50 })`。
   - 输入框 250ms 防抖；发行人筛选改接 `adapter.listIssuers(q)` 异步联想；候选区采用固定行高轻量虚拟滚动窗口（仅渲染可视区 + 上下 5 行缓冲）；已选成员元信息存 `selectedMap: Map<string, BondMeta>`，彻底移除全量 `catalog.filter` / `catalog.find`。
2. **现有看板组件全面迁入统一异步适配器契约（P0-1）与读数性能优化**：
   - **`Observatory.jsx`**：彻底移除旧 `adapter.loadSelection` 及 `adapter.catalog` / `adapter.families` / `adapter.curveCoverage` 读取；启动时调用 `adapter.getMeta()` 初始化 `defaultIds`、`calendarBounds`、`curveFamilies`、`facets` 并维护 `selectedMap: Map<string, BondMeta>`；选券变化时调用 `adapter.getSelection(...)` 拉取走势、筹码与 `coverageAlerts`；所有 `.find(b => b.id === id)` 替换为 `selectedMap.get(id)`。
   - **`PublicConfig.jsx`**：移除对 `adapter.catalog` / `adapter.families` / `adapter.curveCoverage` 的直接访问，全部改为消费 `meta`（来自 `getMeta()`）与 `selectedMap`（`selectedMap.get(id)`）。
   - **`ComparePanel.jsx`**：移除旧 `adapter.loadSelection` 与 `adapter.catalog` 依赖，主走势消费 `getSelection`（默认 `details: false`）；仅当用户点击展开“逐笔明细”或切到逐笔口径时按需调用 `adapter.getTradesPage({ bondCode, start, end, page, pageSize })` 分页加载。
   - **`ChipsPanel.jsx`**：移除对 `adapter.catalog` / `adapter.loadSelection` 的直接依赖，消费 `getSelection` 返回数据与 `selectedMap`。
   - **`Readout.jsx`**：使用 `useMemo` 预建 `Map<laneId, Map<date, row>>`，悬停读数复杂度从 $O(N \times M)$ 降至 $O(1)$。
3. **升级硬编码色值门禁与合并重复样式（P1-5）**：
   - **合并/清理第二份样式文件**：将 `site/app/src/content/dashboard/observatory.css` 中的有效布局规则合并至统一看板样式（`site/app/src/content/shared/observatory/observatory.css`）并删除 `site/app/src/content/dashboard/observatory.css`，消除双份 CSS 漂移。
   - **全量清零 `site/app/src/content/` 硬编码 Hex 色值**：将 `observatory.css`、`Plots.jsx`、`ChipsPanel.jsx`、`Observatory.jsx` 及 `site/app/src/content/` 下所有文件内的任意 `#([0-9a-fA-F]{3,8})` 硬编码色值全部迁入 `site/app/src/styles/themes.css`（使用 8 色图表色板 `--chart-1`～`--chart-8`、坐标/网格/参考线变量 `--chart-axis`/`--chart-grid`/`--chart-guide` 与告警色变量）；全数值区强制 `tabular-nums`。
   - `Observatory.jsx` 的 `exportPlots` 导出独立 `.svg` 时通过 `getComputedStyle(node)` 将全部 `var(--...)` 实时固化为 Hex/RGB 值。
4. **新建 `site/app/src/components/CoverageBanner.jsx` 并挂载至 `Observatory.jsx` 顶部**：
   - 消费 `selection.coverageAlerts`，按三态规则渲染（`approxOutstanding` / `missingWindInterbank` / 静默），配色全部引用 `themes.css` 告警色变量，附可点击“口径说明”弹窗解释 `OK` / `NO_TRADE` / 未采集三态区别。

#### 3. Refactor & Verify（绿灯验证）
```bash
cd site/app && npm test && npm run build:local
! grep -rnE "#([0-9a-fA-F]{3,8})\b" src/content/
test ! -e src/content/dashboard/observatory.css
npx playwright test tests/e2e/phase1-observatory.spec.mjs
```
- **预期输出**：单测、构建、全目录硬编码色值 `grep`（0 命中）、重复 `observatory.css` 删除校验与 Playwright 端到端验收全部通过，退出码 `0`。

#### 4. 验收条件（对照 Spec G1/R1.2, G2/R2.1-R2.3）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| `Observatory` / `ChipsPanel` / `ComparePanel` / `PublicConfig` / `BondPicker` 全部迁入统一异步适配器契约（`getMeta` / `queryBasket` / `listIssuers` / `getSelection` / `getTradesPage` + `selectedMap`），彻底脱离旧同步 `catalog` / `loadSelection`；`site/app/src/content/` 全目录零硬编码色值且仅保留单一看板样式源；5 万券下选券、翻页与悬停读数流畅无卡顿；双口径提示条精准提示近似存量与缺 Wind，对 `NO_TRADE` 绝不误报。 | 1. `site/app/src/content/` 全目录 `#([0-9a-fA-F]{3,8})` 静态 `grep` 命中数 = `0`，`src/content/dashboard/observatory.css` 存在数 = `0`；<br>2. `src/content/` 中旧 `loadSelection\|adapter\.catalog\|adapter\.families\|adapter\.curveCoverage` 残留数 = `0`；<br>3. 导出独立 `.svg` 中 `var(--` 残留数 = `0`；<br>4. 5 万券下 `BondPicker` 单页请求条数 `== 50`，虚拟列表常驻 DOM 行数 `<= 25`，翻页/悬停主线程长任务 `< 50ms`；<br>5. 选中 `240531.SH` 提示条可见、选中 `232480007.IB` 提示条可见且显示缺失天数 `>= 15`、单选 `232680045.IB` 提示条 DOM 数 `== 0`。 |

---

### Task 1.7 · 数据集浏览器 + 双格式数据包导入导出与冲突清单 UI + 设置页

- **前置依赖**：`Task 1.3`、`Task 1.4`、`Task 1.5`
- **对应需求**：`G1(R1.2)`、`G4(R4.1/R4.2)`、`G5(R5.2)`（纯普通用户视角，零云端/管理员元素）

#### 1. Red（先写失败测试）
- **新建测试文件**：
  - `site/app/tests/dataset-and-settings.test.mjs`
  - `tests/e2e/phase1-dataset-packages.spec.mjs`（Playwright 端到端测试）
- **核心测试函数与失败断言**：
  1. `test_dataset_browser_lists_bonds_and_switches_9_tables()`：进入 `数据集浏览器`，断言顶部存在「债券表（6 张单券子表）/ 公共参考表（3 张公共基础设施表）」视图切换区；默认「债券表」视图展示 20～30 只黄金样本（含 10 只核心验收券），点开 `232680045.IB` 切换 6 个单券业务表 Tab，在 `wind_interbank_daily` 中 `NO_TRADE` 行数值列显示 `—`、状态显示 `NO_TRADE（已查无成交）`；切至顶部「公共参考表」视图可分别查看 `market_calendar` / `curve_registry` / `benchmark_curves`（合计 9 张独立业务表）。
  2. `test_dataset_date_filter_and_delete_confirm_modes()`：按日期区间过滤明细行数正确缩减；触发“清理指定日期段”与“删除整只券”均弹出二次确认框（展示受影响代码与日期），取消不发请求，确认后调用 `POST /api/dataset/delete` 并实时刷新列表。
  3. `test_package_ui_import_blocked_and_conflict_table_50_cap()`：
     - 上传缺 DM 新券包 → UI 展示拦截原因清单且禁用“确认入库”按钮（无有效可入库项时）；
     - 上传含 68 处同键冲突的包 → UI 展示“共检测到 68 处同键冲突（当前展示前 50 条，入库将保留本地库原值不覆盖）”及 50 行对比表（`本地库端值 vs 导入包端值`）；点击确认入库后提示成功且本地原值不变。
  4. `test_settings_page_theme_status_and_zero_admin_elements()`：进入 `设置` 页，断言展示双皮肤切换、本地数据库路径、Schema 版本 `v2`、日历截止日 `2027-12-31` 及数据包快捷入口；页面与全局 DOM 中**零**管理员口令框或云端发布字样。
- **预期红灯**：运行 `npx playwright test tests/e2e/phase1-dataset-packages.spec.mjs` 报页面组件不存在或定位超时。

#### 2. Green（具体实现步骤）
1. **新建 `site/app/src/pages/DatasetBrowserPage.jsx`**：
   - **顶部视图切换区（P2-2）**：提供明确的分段切换器「**债券表（6 张单券子表）** / **公共参考表（3 张公共基础设施表：`market_calendar` / `curve_registry` / `benchmark_curves`）**」，并与工具条右侧“数据包导入/导出”抽屉触发按钮并列呈现。
   - **债券表视图**：顶部工具条支持关键词搜索、市场筛选、口径筛选（全部 / DM 近似存量 / 缺 Wind 银行间）、分页器（50 条/页）；点击单只券打开 6 个独立单券子表 Tab（`dm_valuations` 每日估值、`dm_trades` 逐笔成交、`wind_interbank_daily` Wind 银行间日量价、`dm_exchange_daily` DM 交易所日量价、`historical_outstanding` 历史存量、`bonds` 基本要素），支持起止日期过滤与单表 CSV 导出。
   - **公共参考表视图**：直接展示 3 张公共基础设施表 Tab（`market_calendar`、`curve_registry`、`benchmark_curves`），对接 `GET /api/dataset/public/{table}` 只读分页查看与日期/市场过滤。
   - 删除二次确认弹窗组件 `DeleteConfirmModal.jsx`：单选 `mode: "bond"`（删除整只券）或 `mode: "date_range"`（仅清理指定日期段，必填起止日），显式列出目标债券代码与影响说明，确认后刷新列表并使看板缓存失效。
2. **新建 `site/app/src/components/PackageTransferDrawer.jsx`**：
   - 导出标签页：选择 `.xlsx` 或 `.sqlite`、勾选当前筛选券/指定券/全部券及是否包含公共表，触发 `/api/packages/export` 下载。
   - 导入标签页：文件拖拽/选择上传 → 调用 `/api/packages/preview` → 渲染三段结果卡片：① 拦截新券清单（`blocked_new_bonds`）、② 可新增/差量追加统计、③ 同键冲突对比表（展示 `conflicts_preview` 最多 50 行 + 明确提示 `total_conflicts` 与“本地原值不被覆盖”声明）→ 点击“确认写入有效数据”调用 `/api/packages/commit`。
3. **新建 `site/app/src/pages/SettingsPage.jsx`**：
   - 消费 `GET /api/settings/status`，展示双皮肤实时切换卡片、本地库路径/体积/Schema 版本/12 表行数、公共日历截止日（`2027-12-31`）、快捷打开 `PackageTransferDrawer` 按钮；阶段一严禁渲染管理员解锁表单。
4. **接入 `DesktopShell.jsx` 路由**：将 `数据集浏览器` 与 `设置` 指向真实页面。

#### 3. Refactor & Verify（绿灯验证）
```bash
cd site/app && npm test
npx playwright test tests/e2e/phase1-dataset-packages.spec.mjs
```
- **预期输出**：单测与 Playwright 全流程用例通过，退出码 `0`。

#### 4. 验收条件（对照 Spec G1/R1.2, G4/R4.1-R4.2, G5/R5.2）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 数据集浏览器顶部清晰区分「债券表（6 张单券子表）」与「公共参考表（3 张公共基础设施表）」两大视图，以纯普通用户视角完整呈现 9 张业务表分离明细，`NO_TRADE` 与 `DM 近似` 标签语义清晰；按日期过滤与两种删除模式均受二次确认保护；双格式数据包导入导出流程清晰防呆，冲突清单直观对比且不覆盖本地值；设置页信息准确无管理员元素。 | 1. 顶部 2 大视图切换区完备，可独立切换检视的业务表 Tab 总数 `== 9`（债券表 6 + 公共参考表 3：`market_calendar`/`curve_registry`/`benchmark_curves`）；<br>2. `NO_TRADE` 行数值列显示 `—` 且含 `NO_TRADE` 标签；<br>3. 68 处冲突包导入预览表格渲染行数 `== 50` 且文案明确包含总数 `68`；<br>4. 删除二次确认弹窗点击“取消”时 `POST /api/dataset/delete` 请求数 `== 0`，点击“确认”后请求返回 HTTP `200` 且列表行数即时更新；<br>5. 数据集浏览器与设置页 DOM 对 `云端发布\|管理员口令\|Supabase` 匹配数 = `0`。 |

---

### Task 1.8 · 最小 Tauri v2 + PyInstaller Sidecar 双端打包与阶段一全量收官验收

- **前置依赖**：`Task 1.2`、`Task 1.6`、`Task 1.7`
- **对应需求**：`G1(R1.1)`（无 Python 环境开箱即用、冷启动内置样本、动态端口、防进程残留锁库）、Spec §4 阶段一全部 4 条收官标志

#### 1. Red（先写失败测试）
- **新建测试文件**：
  - `tests/backend/test_sidecar_lifecycle.py`
  - `src-tauri/src/sidecar.rs` 内置 `#[cfg(test)] mod tests`
- **核心测试函数与失败断言**：
  1. `test_cold_start_copies_golden_db_atomically(tmp_path)`：设置空 `BOND_OBS_DATA_DIR`，模拟 `sys._MEIPASS` 指向含 `golden_observatory.sqlite` 的临时目录，调用 `bootstrap_cold_start()`，断言目标库自动生成、SHA-256 与内置黄金样本一致且无残留 `.tmp` 文件。
  2. `test_sidecar_dynamic_port_health_and_graceful_shutdown(tmp_path)`：以随机空闲端口 + 随机 32 字节 `BOND_OBS_TOKEN`（经环境变量注入）拉起打包后的 Sidecar 二进制，轮询 `/api/health` 在 `< 5s` 内返回 `200`；随后发送 `POST /api/shutdown`，断言进程在 `<= 2s` 内退出（`returncode == 0`），连续重启 3 次均无 `database is locked` 且退出后残留进程数 `== 0`。
  3. `test_rust_port_allocation_and_token_entropy`（`cargo test`）：验证 Rust `allocate_free_port()` 返回 `> 1024` 可用端口，`generate_local_token()` 返回 64 字符小写十六进制高熵字符串且两次调用不相等。
- **预期红灯**：运行 `pytest tests/backend/test_sidecar_lifecycle.py` 与 `cargo test --manifest-path src-tauri/Cargo.toml` 报文件/二进制不存在。

#### 2. Green（具体实现步骤）
1. **新建 `backend/sidecar_entry.py`**：
   - 冷启动复用 Task 1.2 的 `backend.app.db.bootstrap.bootstrap_cold_start(data_dir)`（直接原子拷贝内置 `golden_observatory.sqlite`、校验 `PRAGMA quick_check` 与 `user_version == 2` 并确保 `fallback_calendar.json` 就位）。
   - `main()`：仅从环境变量读取 `BOND_OBS_PORT` 与 `BOND_OBS_TOKEN`（禁止 CLI 参数传 Token 防 `ps` 泄露），实例化 `uvicorn.Server` 并将真实退出回调 `on_shutdown=lambda: setattr(server, "should_exit", True)` 注入 `create_app(...)`（闭合 Task 1.3 P0-6 依赖注入），绑定 `127.0.0.1:{port}` 启动服务。
2. **新建 `backend/bond_observatory_sidecar.spec`**：
   - 显式 `datas` 内置：`golden_observatory.sqlite`、`golden_observatory.sqlite.sha256`、`golden_manifest.json`、`fallback_calendar.json`、`schema.sql`。
   - 补齐 `hiddenimports`：`uvicorn.logging`, `uvicorn.loops.auto`, `uvicorn.protocols.http.auto`, `uvicorn.lifespan.on`, `openpyxl`, `multipart`。
   - 输出产物按 Tauri `externalBin` 目标三元组命名放入 `src-tauri/binaries/`（`bond-observatory-sidecar-x86_64-pc-windows-msvc.exe`、`bond-observatory-sidecar-aarch64-apple-darwin`）。
3. **新建 `src-tauri/Cargo.toml`、`src-tauri/tauri.conf.json`、`src-tauri/src/sidecar.rs`、`src-tauri/src/main.rs`**：
   - `tauri.conf.json`：配置 `frontendDist: "../site/app/dist-local"`、`externalBin: ["binaries/bond-observatory-sidecar"]`、窗口初始隐藏（握手成功后显示）。
   - `sidecar.rs`：
     - `allocate_free_port() -> u16`（绑定 `127.0.0.1:0` 取端口后释放）与 `generate_local_token() -> String`（32 字节 CSPRNG hex）；
     - 启动 Sidecar 并注入 `BOND_OBS_PORT`、`BOND_OBS_TOKEN`，每 150ms 轮询 `/api/health`（超时 15s），`200 OK` 后显示主窗口；
     - 暴露 `#[tauri::command] fn get_backend_config() -> BackendConfig { base_url, token }`；
     - 监听 `RunEvent::ExitRequested` / `WindowEvent::CloseRequested`：先调 `POST /api/shutdown` 等待最多 2s，超时强杀进程树（Windows 绑定 Job Object `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` 确保零僵尸进程）。
4. **新建 `scripts/verify_phase1_acceptance.py`**：
   - 一键串联校验：黄金样本 SHA-256 → 后端全量 pytest（含 50k 压测）→ 前端单测与双端构建 `grep` 隔离审计 → Playwright 全量 E2E → Sidecar 3 次启停防锁库验证，输出结构化 PASS/FAIL 汇总报告。

#### 3. Refactor & Verify（绿灯验证）
```bash
pyinstaller --noconfirm backend/bond_observatory_sidecar.spec
(cd site/app && npm run build:local && npm run build:cloud)
cargo test --manifest-path src-tauri/Cargo.toml
cargo tauri build
pytest tests/backend/test_sidecar_lifecycle.py -v
python3 scripts/verify_phase1_acceptance.py
```
- **预期输出**：PyInstaller 与 `cargo tauri build` 生成 `.exe`/`.dmg` 安装包；`verify_phase1_acceptance.py` 全部检查项返回 `PASS`，退出码 `0`。

#### 4. 验收条件（对照 Spec G1/R1.1, Spec §4 标志 1～4）

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| 无 Python 环境的 Windows/macOS 机器双击安装包即开即用，首屏自动加载 20～30 只黄金样本完整渲染看板；启动不冲突端口、不暴露 Token；关闭窗口后后台进程彻底退出，反复重启不锁库。 | 1. 冷启动从双击到 `/api/health` 返回 `200` 耗时 `< 5s`，首屏自动加载 `20 <= bond_count <= 30`（与 `golden_manifest.json` 一致）；<br>2. 进程命令行参数中 `BOND_OBS_TOKEN` 暴露数 = `0`；<br>3. 连续打开/关闭桌面端 3 次：关窗 `2s` 后系统中 `bond-observatory-sidecar` 残留进程数 = `0`，重启 `database is locked` 报错数 = `0`；<br>4. `scripts/verify_phase1_acceptance.py` 退出码 = `0`（通过项 100%）。 |

---

## 4. 阶段一收官总检清单（Spec §4 映射）

全部 4 条收官标志均须自动化命令返回退出码 `0` 且通过双端实机抽检，方可结项进入阶段二：

| Spec §4 收官标志 | 映射任务 | 自动化验收命令 | 硬性通过阈值 |
| :--- | :---: | :--- | :--- |
| **标志 1：零环境打包可运行** | `1.1`, `1.2`, `1.8` | `python3 scripts/build_golden_fixture.py --verify-only && cargo tauri build && pytest tests/backend/test_sidecar_lifecycle.py -v` | 无 Python 机双击可启、首屏 20～30 只黄金样本、`health < 5s`、关窗 2s 后残留进程数 = `0`、连启 3 次锁库报错 = `0` |
| **标志 2：双皮肤与口径提示达标** | `1.2`, `1.3`, `1.5`, `1.6` | `(cd site/app && npm test && npm run build:local && npm run build:cloud) && ! grep -rnE "chatgpt\|DataAppShell\|useDataApp\|data-app-snapshot-sha256" site/app/dist-local site/app/dist-cloud && ! grep -rnE "数据集浏览器\|云端发布控制台\|管理员\|import_plans\|localApiAdapter" site/app/dist-cloud && ! grep -rnE "#([0-9a-fA-F]{3,8})\b" site/app/src/content/ && npx playwright test tests/e2e/phase1-observatory.spec.mjs` | 第三方标识、云端隔离与 `src/content/` 硬编码色值 `grep` 残留数均为 `0`；既有 12 个 `observatory` 单测全绿；双皮肤含 SVG 导出生效；`240531.SH`/`232480007.IB` 提示准确；`232680045.IB` 告警 DOM 数 = `0` |
| **标志 3：大库性能达标** | `1.1`, `1.2`, `1.3`, `1.6` | `python3 scripts/gen_stress_catalog.py --count 50000 --out .tmp/stress_50k.sqlite && BOND_OBS_STRESS_DB=.tmp/stress_50k.sqlite pytest tests/backend/test_api_observatory.py -k stress_50k -v` | 50,000 券搜索/筛选/活跃度排序分页（50 条/页）**P95 `< 100ms`**；前端虚拟列表常驻 DOM 行数 `<= 25`、主线程长任务 `< 50ms` |
| **标志 4：本地管理与数据包达标** | `1.1`, `1.3`, `1.4`, `1.7` | `pytest tests/backend/test_db_schema.py tests/backend/test_api_dataset.py tests/backend/test_package_io.py -v && npx playwright test tests/e2e/phase1-dataset-packages.spec.mjs` | 9 表分离检视与整券/区间删 100% 通过；`.xlsx`/`.sqlite` 新券缺 DM 100% 拦截、缺 Wind 100% 放行、68 处冲突截断前 `50` 条且本地原值覆盖数 = `0` |
| **总检入口** | `1.1`～`1.8` | `python3 scripts/verify_phase1_acceptance.py` | 全量汇总退出码 = `0` |
