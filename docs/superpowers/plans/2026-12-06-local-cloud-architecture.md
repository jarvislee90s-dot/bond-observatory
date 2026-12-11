# Bond Observatory 本地优先 + 云端精选架构 执行计划（Implementation Plan）

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` (recommended) or `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **参考基线文档**：
> - 需求与功能设计说明书：`docs/superpowers/specs/2026-12-06-local-cloud-architecture-design.md`
> - 交互界面线稿与 L1/L2/L3 验收标准：`docs/superpowers/specs/2026-12-06-ui-wireframe-v3.html`
> - macOS Wind 实机探测结论：`docs/macos-wind-probe/README-macos-wind-probe.md`（及已归档结论）

**Goal:** 将 `bond-observatory` 从“Excel + 碎片化静态 JS”彻底改造为“本地瘦身 SQLite + Python FastAPI 本地引擎 + 单代码库双皮肤 React 前端 + Supabase 精选只读云端（Edge Function 管理员鉴权增量同步）”，交付可直接运行的 Windows/macOS 本地 WebUI 及已部署上线的 Cloudflare Pages 云端版，并预埋二期 Tauri 桌面分包兼容性。

**Architecture:**
- **阶段依赖原则**：被广泛依赖的基础设施先行，严格遵循 **Phase A（后端 + SQLite + 数据源 + Supabase 与 Edge Function，全部 TDD）→ Phase B（单代码库 React 前端 + 双皮肤 + 看板复刻与新增页面，非 TDD，严格对照 L1/L2/L3 线稿）→ Phase C（一键启动脚本 + Playwright E2E 自动化测试 + `ui-worker` 视觉子代理验收 + 真实数据迁移与云端部署）**。
- **现有资产复用**：
  - 后端复用 `workflow/export_published_tables.py` 的 9 张表契约与 `load_manifest`、`workflow/vendor/dm_history_mcp/` 的 `DmApiClient` / `collector` / `valuation`、`workflow/wind_source.py` 的 `METRICS` / `STATIC_FIELDS` / `b_*` 公式、`workflow/curve_chinabond.py` 的中债官网曲线采集。
  - 前端复用 `site/app/src/content/shared/observatory/` 下全部核心看板组件（`Observatory.jsx`, `PublicConfig.jsx`, `ChipsPanel.jsx`, `ComparePanel.jsx`, `BondPicker.jsx`, `Basket.jsx`, `Plots.jsx`, `viewModel.js` 等），通过统一 `DataProvider` 接口与原 `shardAdapter.js` 返回结构保持 100% 兼容。
- **二期 Tauri 桌面端预埋**：路径统一走 `platformdirs`（支持 `BOND_OBSERVATORY_HOME` 覆盖）、后端端口动态分配 + `/api/health` + `/api/shutdown`、前端请求基址读取 `window.__API_BASE_URL__`、Wind 驱动按操作系统隔离。

**Tech Stack:** Python 3.10+, FastAPI, Uvicorn, SQLite3 (WAL), `httpx`, `websockets` (零 Playwright 原生 CDP), `openpyxl`, `platformdirs`, `pytest`; Supabase Postgres (RLS) + Deno Edge Function (通过 `SUPABASE_ACCESS_TOKEN` 自动部署，无需人工粘贴); React 19, Vite 8, Recharts 3.8, `@supabase/supabase-js`; Playwright (仅开发态 E2E 验收); Cloudflare Pages (`npx wrangler`).

---

## 文件结构总览与职责边界

### 后端与云端（Phase A，严格 TDD）
- `requirements.txt` — 去掉 `playwright`，新增 `fastapi`, `uvicorn[standard]`, `websockets`, `platformdirs`, `python-multipart`, `pytest`
- `backend/__init__.py`
- `backend/config.py` — 跨平台目录（`platformdirs` / `BOND_OBSERVATORY_HOME`）、`.env` 读取、本地 DM 账号配置持久化、动态端口与二期 Tauri 兼容配置
- `backend/db.py` — 规范化瘦身版 SQLite（WAL + 复合索引）：9 张业务表 + 3 张运行/管理表（`import_plans`, `import_plan_items`, `cloud_selection`）+ 精确值覆盖近似值规则
- `backend/migrate_release.py` — 从已验证正式发布包（`data/releases/20261126-three-issuers-45/pages/`）无损迁移全部 1,141 只券与 9 张业务表至 `data/store/observatory_v2.sqlite`
- `backend/providers/dm_cdp.py` — 零 Playwright 原生 CDP WebSocket 会话刷新器（自动填表、风控/验证码自动前置弹窗）
- `backend/providers/dm_provider.py` — 封装 `DmApiClient`：发行人实时模糊搜索、单主体债券列表、债券静态要素与发行规模提取、逐笔成交与估值拉取、交易所日量价聚合
- `backend/providers/wind_provider.py` — 跨平台 Wind 适配器：`WindowsWindAdapter`（`win32com`）+ `MacOSWindAdapter`（原生 AppleScript `osascript`，20 行/批 + 稳定 3 秒）+ `detect_wind_status()` + 无 Wind 优雅降级（DM 发行规模近似存量）
- `backend/providers/curve_provider.py` — 复用 `workflow/curve_chinabond.py` 增量更新中债基准曲线与交易日历入库
- `backend/template_import.py` — Wind 缺口双表标准模板生成（`Wind银行间日量价` / `Wind历史存量`）+ 上传文件格式与完整度校验 + 确认入库（精确覆盖近似）
- `backend/import_engine.py` — 缺口比对、增量行数/体积/耗时预估与超大批量预警、持久化导入计划、异步队列执行与断点续传（`resume` / `retry_failed` / `discard`）
- `supabase/migrations/001_init.sql` — Supabase 9 张只读公开表（RLS `SELECT` for `anon`）+ 私有表 `admin_config`（RLS 全禁公开）
- `supabase/functions/admin-sync/index.ts` — 管理员口令校验、7 天 HMAC 凭证（绑定 `passcode_version`）、每日/启动在线复验、云端状态统计、增量 upsert 与清理
- `backend/cloud_sync.py` — 初始 1,141→~800 均衡抽样器（按多券发行人抽减 × 期限分档 × 含权均衡）、7 天本地凭证缓存与每日/启动复验、两级缺口检查、云端 Diff 与增量同步代理
- `backend/server.py` — FastAPI 应用装配、CORS、生命周期、`/api/health` & `/api/shutdown`、静态托管 `dist-local/`
- `backend/routers/observatory.py` — `/api/observatory/*`（与原 `shardAdapter.js` 契约对齐）
- `backend/routers/dataset.py` — `/api/dataset/*`（普通用户数据集浏览、明细、导出、删除；零管理员字段）
- `backend/routers/imports.py` — `/api/import/*`（发行人搜索、粘贴解析、计划预估、启动/续传/重试/放弃、曲线更新、模板下载/校验/入库）
- `backend/routers/settings.py` — `/api/settings/*`（DM 账号配置与测连、Wind 状态检测）
- `backend/routers/admin.py` — `/api/admin/*`（独立管理员路由：解锁、每日复验、退出、精选清单维护、均衡初始化、透视统计、Diff 预览、一键增量同步）
- `backend/launcher.py` — 跨平台一键启动器（自动探空闲端口、拉起 Uvicorn、自动打开浏览器）

### 前端（Phase B，单代码库双模式 + 双皮肤，非 TDD）
- `site/app/package.json` & `site/app/vite.config.js` — 移除 `verify-protected-runtime.mjs` 与 ChatGPT/Codex 壳依赖，新增 `@supabase/supabase-js`，支持 `build:local`（产出 `dist-local/`）与 `build:cloud`（产出 `dist-cloud/`，物理裁剪本地与管理员模块）
- `site/app/src/styles/themes.css` & `site/app/src/theme/ThemeContext.jsx` — L1 双皮肤系统（`claude-paper` 暖陶纸质液态玻璃风 ↔ `codex-crisp` Codex 纯净亮白扁平风），持久化至 `localStorage`
- `site/app/src/providers/createDataProvider.js`, `localApiProvider.js`, `supabaseProvider.js` — 统一 `DataProvider` 接口（兼容 `Observatory.jsx` / `PublicConfig.jsx` / `ChipsPanel.jsx` / `ComparePanel.jsx`）
- `site/app/src/App.jsx` & `site/app/src/main.jsx` — 去除 `DataAppRuntime` 与 `chatgpt.site`，按 `VITE_APP_MODE` 渲染本地壳（左侧导航栏 + 右侧画布）或云端纯净顶栏（直接进看板）
- `site/app/src/pages/DashboardPage.jsx` — 复用现有 `DashboardContent` 核心逻辑并挂载口径提示条
- `site/app/src/pages/ImportWizardPage.jsx` — 四步导入向导 + L1 第 3 步执行前汇总与耗时/体量预估 + L1 顶部持久化断点续传横幅 + 曲线更新与模板补数抽屉
- `site/app/src/pages/DatasetBrowserPage.jsx` — 普通用户纯净版数据集浏览器（零云端/管理员元素）
- `site/app/src/pages/SettingsPage.jsx` — DM 账号、Wind 状态、双皮肤切换、库容信息与底部管理员解锁框
- `site/app/src/admin/AdminCloudConsole.jsx` — 完全独立的管理员控制台（仅本地模式且口令校验通过后动态挂载）：L1 样本分布透视图 + 云端精选券池浏览器 + 两级 Diff 预览与一键增量同步

### 启动器、测试与交付（Phase C）
- `启动本地版.cmd` / `启动本地版.command` — Windows / macOS 一键启动脚本
- `tests/backend/test_*.py` — Phase A 全部 TDD 单元与接口集成测试
- `tests/e2e/test_local_and_cloud.spec.mjs` — Playwright 端到端自动化验收测试

---

## Phase A：后端核心、SQLite 存储、数据源与 Supabase 同步（严格 TDD）

> **TDD 铁律**：Phase A 每个 Task 均必须严格执行：**先写失败测试 → 运行 `pytest` 确认因缺实现而失败 → 写最小实现 → 运行 `pytest` 确认全绿**。

### Task 1: 后端依赖、跨平台路径配置与瘦身版 SQLite Schema

**依赖**：无（所有后端模块的底座）

**Files:**
- Modify: `requirements.txt`
- Create: `backend/__init__.py`
- Create: `backend/config.py`
- Create: `backend/db.py`
- Test: `tests/backend/test_config_and_db.py`

- [ ] **Step 1: 更新 `requirements.txt`（彻底移除 `playwright` 运行时依赖）**

将 `requirements.txt` 更新为：
```txt
httpx==0.28.1
python-dotenv==1.2.4
pywin32==312; sys_platform == "win32"
openpyxl==3.1.5
fastapi==0.115.6
uvicorn[standard]==0.34.0
websockets==14.1
platformdirs==4.3.6
python-multipart==0.0.20
pytest==8.3.4
```
运行：`pip install -r requirements.txt`

- [ ] **Step 2: Write the failing test (`tests/backend/test_config_and_db.py`)**

```python
import sqlite3
from pathlib import Path
from backend.config import AppPaths, load_settings
from backend.db import init_db, upsert_outstanding, upsert_daily_market

EXPECTED_TABLES = {
    "bonds",
    "dm_trades",
    "dm_valuations",
    "daily_market",
    "historical_outstanding",
    "trading_calendar",
    "curve_registry",
    "curve_nodes",
    "import_plans",
    "import_plan_items",
    "cloud_selection",
}

def test_app_paths_respects_override_env(tmp_path, monkeypatch):
    monkeypatch.setenv("BOND_OBSERVATORY_HOME", str(tmp_path))
    paths = AppPaths.resolve()
    assert paths.db_path == tmp_path / "store" / "observatory_v2.sqlite"
    assert paths.user_config_path == tmp_path / "user_config.json"

def test_init_db_creates_wal_and_all_tables(tmp_path):
    db_path = tmp_path / "observatory_v2.sqlite"
    conn = init_db(db_path)
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
        assert mode == "wal"
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert EXPECTED_TABLES.issubset(tables)
    finally:
        conn.close()

def test_exact_outstanding_overwrites_approx_but_not_vice_versa(tmp_path):
    conn = init_db(tmp_path / "test.sqlite")
    try:
        upsert_outstanding(conn, [{
            "code": "232680045.IB", "date": "2026-10-30",
            "balance_10k": 200000.0, "balance_source": "dm_issue_size_approx", "is_approx": 1
        }])
        upsert_outstanding(conn, [{
            "code": "232680045.IB", "date": "2026-10-30",
            "balance_10k": 185000.0, "balance_source": "Wind历史存量", "is_approx": 0
        }])
        # Attempting to write an approx record later must NOT overwrite an exact record
        upsert_outstanding(conn, [{
            "code": "232680045.IB", "date": "2026-10-30",
            "balance_10k": 200000.0, "balance_source": "dm_issue_size_approx", "is_approx": 1
        }])
        row = conn.execute(
            "SELECT balance_10k, balance_source, is_approx FROM historical_outstanding WHERE code=? AND date=?",
            ("232680045.IB", "2026-10-30"),
        ).fetchone()
        assert row == (185000.0, "Wind历史存量", 0)
    finally:
        conn.close()
```

- [ ] **Step 3: Run test to verify it fails**

Run: `pytest tests/backend/test_config_and_db.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'backend'`

- [ ] **Step 4: Implement `backend/__init__.py`, `backend/config.py`, `backend/db.py`**

Key implementation details:
- `backend/config.py`: `AppPaths.resolve()` checks `BOND_OBSERVATORY_HOME`; if unset, uses `<project_root>/data` when running inside source repo or `platformdirs.user_data_dir("BondObservatory")` when packaged (Phase 2 Tauri compatibility). `load_settings()` loads `.env` (`SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_ACCESS_TOKEN`, `DM_USERNAME`, `DM_PASSWORD`) and merges local `user_config.json` (WebUI-saved DM creds take precedence over `.env`).
- `backend/db.py`:
  - `init_db(db_path)` enables `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA synchronous=NORMAL;`.
  - Tables strictly mirror `workflow/export_published_tables.py` schemas:
    - `bonds(code PRIMARY KEY, name, issuer, market, interest_start, issue_years, issue_structure, first_exercise_date, maturity_date, exit_date, issue_method, issue_size_10k, remaining_size_10k, bond_type, is_callable, is_perpetual, source_refs, observation_start, observation_end, dm_bond_uni_code, dm_com_uni_code, updated_at)`
    - `dm_trades(code, date, trade_time, source, source_record_id, price, ytm_pct, yte_pct, ytm_years, yte_years, face_10k, amount_yuan, PRIMARY KEY(code, date, source_record_id))` + index `(code, date)`
    - `dm_valuations(code, date, source, price, ytm_pct, yte_pct, ytm_years, yte_years, price_source, ytm_source, yte_source, PRIMARY KEY(code, date))`
    - `daily_market(code, date, market_channel, source, price, face_10k, amount_yuan, is_approx INTEGER DEFAULT 0, PRIMARY KEY(code, date, market_channel))` (`market_channel` in `'IB_WIND'`, `'EX_DM'`, `'IB_TEMPLATE'`)
    - `historical_outstanding(code, date, balance_10k, balance_source, is_approx INTEGER DEFAULT 0, PRIMARY KEY(code, date))` — upsert SQL uses `ON CONFLICT(code, date) DO UPDATE SET ... WHERE excluded.is_approx <= historical_outstanding.is_approx` so exact Wind/template values always overwrite approx DM values, never vice versa.
    - `trading_calendar(market, date, is_open, PRIMARY KEY(market, date))`
    - `curve_registry(family PRIMARY KEY, source, provider_code, enabled, evidence)`
    - `curve_nodes(family, date, tenor, value, source, provider_code, evidence, PRIMARY KEY(family, date, tenor))`
    - `import_plans(plan_id PRIMARY KEY, created_at, updated_at, start_date, end_date, skip_wind INTEGER, status, total_count, done_count, failed_count, estimated_seconds)`
    - `import_plan_items(plan_id, code, name, issuer, market, gap_start, gap_end, status, error_msg, updated_at, PRIMARY KEY(plan_id, code))`
    - `cloud_selection(code PRIMARY KEY, target_start, target_end, added_at)`

- [ ] **Step 5: Run test to verify it passes**

Run: `pytest tests/backend/test_config_and_db.py -v`
Expected: PASS (3 passed)

---

### Task 2: 历史正式发布包无损迁移脚本（1,141 只券 + 9 张表）

**依赖**：Task 1 (`backend/db.py`)

**Files:**
- Create: `backend/migrate_release.py`
- Test: `tests/backend/test_migrate_release.py`

- [ ] **Step 1: Write the failing test (`tests/backend/test_migrate_release.py`)**

```python
import gzip, hashlib, json
from pathlib import Path
from backend.db import init_db
from backend.migrate_release import migrate_release_dir

def _write_gz(path: Path, obj: dict) -> str:
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    (path.with_name(path.name + ".gz")).write_bytes(gzip.compress(raw))
    return hashlib.sha256(raw).hexdigest()

def test_migrate_release_populates_all_business_tables_idempotently(tmp_path):
    pages = tmp_path / "pages"
    pages.mkdir()
    cal_sha = _write_gz(pages / "data/calendar.json", {
        "version": "v1",
        "calendar": {"IB": ["2026-10-30"], "SH": ["2026-10-30"]},
        "closedCalendar": {"IB": ["2026-10-31"]},
    })
    bond_sha = _write_gz(pages / "data/bond_232680045.json", {
        "version": "v1",
        "observations": [
            {"id": "232680045.IB", "date": "2026-10-30", "kind": "valuation", "price": 99.71,
             "ytmPct": 2.1, "ytePct": None, "ytmYears": 2.0, "yteYears": None,
             "basis": "DM中债", "source": {"source": "DM", "price_source": "中债"}},
        ],
        "quantities": [
            {"id": "232680045.IB", "date": "2026-10-30", "face10k": 332000, "amountYuan": 3324050400,
             "avgPrice": 100.122, "outstanding10k": 50000, "source": "Wind银行间", "balanceSource": "Wind历史存量"},
        ],
    })
    curve_sha = _write_gz(pages / "data/curve_cnbd.json", {
        "version": "v1",
        "curveNodes": [{"family": "中债国债", "date": "2026-10-30", "tenor": 3.0, "value": 1.65, "source": "中债官网"}],
    })
    manifest = {
        "observatoryManifest": {
            "version": "v1",
            "layout": "bond-history-v1",
            "catalog": [{
                "id": "232680045.IB", "kind": "bond", "code": "232680045.IB",
                "name": "23测试MTN001", "issuer": "测试发行人", "market": "IB",
                "interestStart": "2023-10-30", "maturityDate": "2028-10-30",
            }],
            "families": ["中债国债"],
            "shards": [
                {"kind": "calendar", "path": "data/calendar.json", "sha256": cal_sha},
                {"kind": "bondDaily", "bond": "232680045.IB", "path": "data/bond_232680045.json", "sha256": bond_sha},
                {"kind": "curve", "family": "中债国债", "path": "data/curve_cnbd.json", "sha256": curve_sha},
            ],
        }
    }
    snap_raw = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
    snap_sha = hashlib.sha256(snap_raw).hexdigest()
    (pages / f"snapshot.{snap_sha}.json").write_bytes(snap_raw)
    (pages / "index.html").write_text(f'<meta name="bond-observatory-snapshot" content="snapshot.{snap_sha}.json">', encoding="utf-8")

    db_path = tmp_path / "out.sqlite"
    summary1 = migrate_release_dir(pages, db_path)
    summary2 = migrate_release_dir(pages, db_path)  # idempotent
    assert summary1["bonds"] == 1
    assert summary2["bonds"] == 1
    assert summary1["valuations"] == 1
    assert summary1["curve_nodes"] == 1
    assert summary1["calendar"] >= 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/backend/test_migrate_release.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'backend.migrate_release'`

- [ ] **Step 3: Implement `backend/migrate_release.py`**

Reuse `workflow.export_published_tables.load_manifest` and exact shard decoding logic from `workflow/export_published_tables.py` so every single field in the 9 sheets of `全量数据_20261126.xlsx` is mapped cleanly into `observatory_v2.sqlite` inside batch transactions (commit per 50 bonds for speed), returning row counts + final file size in MB. Expose CLI: `python -m backend.migrate_release [--pages DIR] [--db PATH]`.

- [ ] **Step 4: Run unit test + dry-run real migration on `data/releases/20261126-three-issuers-45/pages`**

Run: `pytest tests/backend/test_migrate_release.py -v`
Expected: PASS
Then run real migration: `python -m backend.migrate_release`
Expected: Migrates 1,141 bonds, prints counts for all 9 tables, and outputs `observatory_v2.sqlite` size **< 300 MB** (vs old 6.0 GB).

---

### Task 3: 原生轻量 CDP DM 会话与采集 Provider（零 Playwright）

**依赖**：Task 1 (`backend/config.py`)

**Files:**
- Create: `backend/providers/__init__.py`
- Create: `backend/providers/dm_cdp.py`
- Create: `backend/providers/dm_provider.py`
- Test: `tests/backend/test_dm_provider.py`

- [ ] **Step 1: Write the failing test (`tests/backend/test_dm_provider.py`)**

```python
import pytest
from backend.providers.dm_cdp import extract_dm_metadata_from_request, detect_risk_control_dom
from backend.providers.dm_provider import DMProvider

def test_extract_dm_metadata_parses_v_qintl_and_permissions():
    obs = {}
    extract_dm_metadata_from_request(
        obs,
        url="https://rest.innodealing.com/mix/trade/com/detail/paging?v=2.1&qIntl=0",
        post_data='{"comUniCode": 1001, "bondUniCode": 2002, "brokerPermissionSet": [1, 2, 3]}',
        target={"kind": "bond", "comUniCode": 1001, "bondUniCode": 2002},
    )
    assert obs["v"] == "2.1"
    assert obs["qIntl"] == "0"
    assert obs["permissions"] == [1, 2, 3]

def test_detect_risk_control_triggers_foreground_prompt():
    assert detect_risk_control_dom(has_captcha=True, url="https://web.innodealing.com/auth-service/signin") is True
    assert detect_risk_control_dom(has_captcha=False, url="https://web.innodealing.com/dashboard") is False

def test_dm_provider_search_issuers_and_list_bonds_with_mock_client():
    class FakeClient:
        def search(self, kw):
            return {
                "onshoreIssuerWithScore": {"results": [{"comUniCode": 88, "comFullName": "厦门建发集团有限公司"}]},
                "onshoreBondWithScore": {"results": [
                    {"bondCode": "240531.SH", "bondShortName": "24建集Y1", "bondFullName": "厦门建发可续期公司债券",
                     "comFullName": "厦门建发集团有限公司", "bondUniCode": 9901, "comUniCode": 88}
                ]},
            }
        def post(self, path, body):
            return {"data": {"list": [{
                "bondCode": "240531.SH", "bondShortName": "24建集Y1", "comFullName": "厦门建发集团有限公司",
                "bondUniCode": 9901, "comUniCode": 88, "issueSize": 20.0, "remainingSize": 20.0,
                "carryDate": "2024-01-25", "maturityDate": "2027-01-25", "termStructure": "3+N",
            }]}}
        def close(self): pass

    provider = DMProvider(client_factory=lambda: FakeClient())
    issuers = provider.search_issuers("厦门建发")
    assert issuers[0]["com_uni_code"] == 88
    bonds = provider.list_issuer_bonds(88)
    assert len(bonds) == 1
    assert bonds[0]["code"] == "240531.SH"
    assert bonds[0]["issue_size_10k"] == 200000.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/backend/test_dm_provider.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `backend/providers/dm_cdp.py` and `backend/providers/dm_provider.py`**

- `backend/providers/dm_cdp.py`:
  - Auto-discovers Chrome/Edge binary on Windows (`Program Files\Google\Chrome`, `Microsoft\Edge`) and macOS (`/Applications/Google Chrome.app`, `/Applications/Microsoft Edge.app`).
  - Launches with `--remote-debugging-port` (reusing `browser_bootstrap.py` logic), connects directly via `websockets.sync.client` to `/json` WebSocket debugger URL.
  - Sends native CDP commands (`Network.enable`, `Page.navigate`, `Runtime.evaluate` to fill `#inputUsername`, `#inputPassword`, check `#approve-privacy`, click login) and listens to `Network.requestWillBeSent` + `Network.getCookies` to capture `cookies`, `device_id`, `v`, `qIntl`, `brokerPermissionSet` with **zero Playwright dependency**.
  - If captcha/SMS/risk-control DOM appears (`detect_risk_control_dom`), brings the browser window to foreground (`Page.bringToFront`) and waits up to 120s for human completion before capturing session.
- `backend/providers/dm_provider.py`:
  - Reuses `workflow/vendor/dm_history_mcp/client.py` (`DmApiClient`), `collector.py`, `valuation.py`, and `workflow/dm_only.py` exchange daily aggregation.
  - Exposes: `search_issuers(keyword)` (1 request), `list_issuer_bonds(com_uni_code)` (1 request returning static profile + activity fields + issue size), `resolve_paste_items(raw_text)` (deduplicate + identify ambiguous/unresolved items), `fetch_bond_history(target, start, end)`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/backend/test_dm_provider.py -v`
Expected: PASS

---

### Task 4: 跨平台 Wind 适配器与优雅降级（Win COM + Mac AppleScript）

**依赖**：Task 1 (`backend/db.py`)

**Files:**
- Create: `backend/providers/wind_provider.py`
- Test: `tests/backend/test_wind_provider.py`

- [ ] **Step 1: Write the failing test (`tests/backend/test_wind_provider.py`)**

```python
from backend.providers.wind_provider import (
    detect_wind_status,
    build_macos_applescript,
    apply_wind_or_fallback,
)
from backend.db import init_db

def test_detect_wind_status_never_raises_on_unsupported_os(monkeypatch):
    monkeypatch.setattr("sys.platform", "linux")
    status = detect_wind_status()
    assert status["available"] is False
    assert status["mode"] == "degraded"

def test_build_macos_applescript_uses_b_formulas_and_20_row_batch():
    script = build_macos_applescript(
        requests=[("232680045.IB", "2026-10-30")],
        workbook_path="/tmp/probe.xlsx",
    )
    assert "b_dq_volume" in script
    assert "b_info_outstandingbalance" in script
    assert "Microsoft Excel" in script

def test_apply_wind_or_fallback_writes_dm_issue_size_approx_when_no_wind(tmp_path):
    conn = init_db(tmp_path / "fallback.sqlite")
    try:
        conn.execute(
            "INSERT INTO bonds(code, name, issuer, market, issue_size_10k) VALUES (?,?,?,?,?)",
            ("232680045.IB", "23建发MTN005", "厦门建发", "IB", 200000.0),
        )
        conn.commit()
        res = apply_wind_or_fallback(
            conn, code="232680045.IB", trading_dates=["2026-10-30", "2026-11-02"],
            wind_adapter=None, skip_wind=True,
        )
        assert res["mode"] == "degraded"
        rows = conn.execute(
            "SELECT date, balance_10k, balance_source, is_approx FROM historical_outstanding WHERE code=? ORDER BY date",
            ("232680045.IB",),
        ).fetchall()
        assert rows == [
            ("2026-10-30", 200000.0, "dm_issue_size_approx", 1),
            ("2026-11-02", 200000.0, "dm_issue_size_approx", 1),
        ]
    finally:
        conn.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/backend/test_wind_provider.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `backend/providers/wind_provider.py`**

- `detect_wind_status()`:
  - On `win32`: checks Excel COM + `COMAddIns.Item('WDF.Addin').Connect` inside `try/except`, never raises.
  - On `darwin`: checks `/Applications/Microsoft Excel.app` (or `/Volumes/Macintosh HD/Applications/Microsoft Excel.app`) and `~/Library/Group Containers/UBF8T346G9.Office/User Content.localized/Add-ins/WindAddin/bin/libExcelAddin.dylib`.
  - Returns `{available, platform, driver, mode, reason}`.
- `WindowsWindAdapter`: wraps existing `workflow.wind_source.WindSession` (20 rows/batch, `b_dq_volume`, `b_dq_amount`, `b_dq_avgprice`, `b_info_outstandingbalance`).
- `MacOSWindAdapter`: executes native AppleScript via `subprocess.run(["osascript", "-e", script])` using the exact verified `b_*` formulas from `docs/macos-wind-probe`, 20 rows/batch, polling until stable 3 seconds (max 60s), filtering Wind `0` values on inactive/non-trading days.
- `apply_wind_or_fallback(...)`: if Wind available and not skipped, fetches and writes exact `is_approx=0`; otherwise writes `historical_outstanding` from `bonds.issue_size_10k` with `balance_source='dm_issue_size_approx', is_approx=1` and leaves interbank `daily_market` absent (no error).

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/backend/test_wind_provider.py -v`
Expected: PASS

---

### Task 5: 中债基准曲线更新与 Wind 缺口标准模板校验导入

**依赖**：Task 1 (`backend/db.py`)

**Files:**
- Create: `backend/providers/curve_provider.py`
- Create: `backend/template_import.py`
- Test: `tests/backend/test_curve_and_template.py`

- [ ] **Step 1: Write the failing test (`tests/backend/test_curve_and_template.py`)**

```python
from io import BytesIO
import openpyxl
from backend.db import init_db
from backend.template_import import generate_wind_gap_template, validate_template_upload, commit_template_upload

def test_generate_and_validate_template_rejects_bad_rows_and_commits_valid(tmp_path):
    raw_xlsx = generate_wind_gap_template()
    wb = openpyxl.load_workbook(BytesIO(raw_xlsx))
    assert set(wb.sheetnames) == {"Wind银行间日量价", "Wind历史存量"}

    # Populate 1 valid row + 1 invalid negative volume row
    ws_daily = wb["Wind银行间日量价"]
    ws_daily.append(["232680045.IB", "2026-10-30", "模板补数", 100.12, 332000, 3324050400])
    ws_daily.append(["BAD_CODE", "2026-99-99", "模板补数", -5, -1, 0])
    ws_bal = wb["Wind历史存量"]
    ws_bal.append(["232680045.IB", "2026-10-30", 185000.0, "模板补数"])

    buf = BytesIO()
    wb.save(buf)
    conn = init_db(tmp_path / "tpl.sqlite")
    try:
        report = validate_template_upload(conn, buf.getvalue(), filename="patch.xlsx")
        assert report["valid_daily_count"] == 1
        assert report["valid_outstanding_count"] == 1
        assert len(report["errors"]) >= 1

        # Clean valid workbook commits and overwrites approx outstanding
        conn.execute(
            "INSERT INTO historical_outstanding VALUES (?,?,?,?,?)",
            ("232680045.IB", "2026-10-30", 200000.0, "dm_issue_size_approx", 1),
        )
        conn.commit()
        applied = commit_template_upload(conn, report["preview_payload"])
        assert applied["daily_upserted"] == 1
        assert applied["outstanding_upserted"] == 1
        row = conn.execute(
            "SELECT balance_10k, is_approx FROM historical_outstanding WHERE code='232680045.IB' AND date='2026-10-30'"
        ).fetchone()
        assert row == (185000.0, 0)
    finally:
        conn.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/backend/test_curve_and_template.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `backend/providers/curve_provider.py` and `backend/template_import.py`**

- `backend/providers/curve_provider.py`: wraps `workflow/curve_chinabond.py` (`TREE`, `QUERY`, `refresh_dates`) to incrementally fetch enabled ChinaBond curves up to `target_date` directly into `curve_nodes` and update `trading_calendar`.
- `backend/template_import.py`:
  - `generate_wind_gap_template()` creates Excel with 2 sheets (`Wind银行间日量价`, `Wind历史存量`) matching `SCHEMAS` in `workflow/export_published_tables.py` with bilingual headers + sample format note.
  - `validate_template_upload(conn, content_bytes, filename)` checks required columns, regex `[A-Za-z0-9]+\.(IB|SH|SZ)`, ISO date validity, positive numbers, duplicate `(code, date)` detection, and coverage gap summary against requested bonds.
  - `commit_template_upload(conn, payload)` writes validated rows with `is_approx=0` (overwriting DM approximations).

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/backend/test_curve_and_template.py -v`
Expected: PASS

---

### Task 6: 持久化导入计划、耗时/体量预估与断点续传引擎

**依赖**：Task 1, Task 3, Task 4

**Files:**
- Create: `backend/import_engine.py`
- Test: `tests/backend/test_import_engine.py`

- [ ] **Step 1: Write the failing test (`tests/backend/test_import_engine.py`)**

```python
from backend.db import init_db
from backend.import_engine import preview_import_plan, create_import_plan, execute_import_plan

def test_preview_computes_gaps_duration_and_large_batch_warning(tmp_path):
    conn = init_db(tmp_path / "plan.sqlite")
    try:
        conn.execute(
            "INSERT INTO bonds(code, name, issuer, market, observation_start, observation_end) VALUES (?,?,?,?,?,?)",
            ("232680045.IB", "23建发MTN005", "厦门建发", "IB", "2024-01-01", "2026-10-30"),
        )
        conn.commit()
        preview = preview_import_plan(
            conn,
            bonds=[
                {"code": "232680045.IB", "name": "23建发MTN005", "issuer": "厦门建发", "market": "IB"},
                {"code": "240531.SH", "name": "24建集Y1", "issuer": "厦门建发", "market": "SH"},
            ],
            start_date="2024-01-01",
            end_date="2026-12-01",
            skip_wind=False,
        )
        assert preview["summary"]["new_count"] == 1
        assert preview["summary"]["incremental_count"] == 1
        assert preview["summary"]["estimated_seconds"] > 0
        assert preview["summary"]["estimated_rows"] > 0
        assert preview["summary"]["large_batch_warning"] is False
    finally:
        conn.close()

def test_persisted_plan_resumes_after_mid_batch_interruption(tmp_path):
    conn = init_db(tmp_path / "resume.sqlite")
    try:
        preview = preview_import_plan(
            conn,
            bonds=[
                {"code": "B1.IB", "name": "债1", "issuer": "主1", "market": "IB"},
                {"code": "B2.IB", "name": "债2", "issuer": "主1", "market": "IB"},
            ],
            start_date="2026-10-01",
            end_date="2026-10-31",
            skip_wind=True,
        )
        plan_id = create_import_plan(conn, preview)
        calls = []
        def flaky_worker(item):
            calls.append(item["code"])
            if item["code"] == "B2.IB" and calls.count("B2.IB") == 1:
                raise ConnectionError("network drop")

        # First run: B1 succeeds, B2 fails -> plan remains active/interrupted
        execute_import_plan(conn, plan_id, worker_fn=flaky_worker)
        status1 = conn.execute("SELECT status, done_count, failed_count FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
        assert status1 == ("interrupted", 1, 1)

        # Resume run: B1 is skipped, B2 retried and succeeds -> plan completed
        execute_import_plan(conn, plan_id, worker_fn=flaky_worker, resume=True)
        status2 = conn.execute("SELECT status, done_count, failed_count FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
        assert status2 == ("completed", 2, 0)
        assert calls == ["B1.IB", "B2.IB", "B2.IB"]
    finally:
        conn.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/backend/test_import_engine.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `backend/import_engine.py`**

- `preview_import_plan(conn, bonds, start_date, end_date, skip_wind)`:
  - Compares each bond against `bonds.observation_start/observation_end` in SQLite to classify `skip` / `incremental` / `new` and exact `(gap_start, gap_end)` + missing trading days.
  - Estimates rows, DB size delta (MB), and duration using empirical rates (DM ~2.5s/bond-year + Wind 13s per 20 trading days when `.IB` and not skipped). Sets `large_batch_warning=True` when `active_bonds >= 200` or `estimated_seconds >= 1800`.
- `create_import_plan(conn, preview)` persists to `import_plans` + `import_plan_items`.
- `execute_import_plan(conn, plan_id, worker_fn, resume=False)` runs asynchronously in background thread, committing each bond immediately upon completion so crash/network drop preserves exact checkpoint until all gaps are filled or user explicitly discards the plan.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/backend/test_import_engine.py -v`
Expected: PASS

---

### Task 7: Supabase 数据库 Schema、只读 RLS、Edge Function 自动部署与管理员同步引擎

**依赖**：Task 1, Task 2（含已迁移的 1,141 只券用于均衡抽样）

> **关于部署方式（回答用户关切）**：因 `.env` 中已验证有效的 `SUPABASE_ACCESS_TOKEN`，本 Task 的 SQL 建表与 Edge Function 部署均通过脚本/CLI 自动完成，**无需你手工在网页复制粘贴代码**。管理员初始口令将从 `.env` 或首次初始化脚本安全写入 `admin_config` 表，之后你可随时登录 Supabase 后台改值立即生效。

**Files:**
- Create: `supabase/migrations/001_init.sql`
- Create: `supabase/functions/admin-sync/index.ts`
- Create: `backend/cloud_sync.py`
- Create: `backend/deploy_supabase.py`
- Test: `tests/backend/test_cloud_sync.py`

- [ ] **Step 1: Write the failing test (`tests/backend/test_cloud_sync.py`)**

```python
from datetime import datetime, timedelta, timezone
from backend.db import init_db
from backend.cloud_sync import (
    select_balanced_subset,
    AdminTokenStore,
    compute_cloud_diff,
)

def test_select_balanced_subset_caps_heavy_issuers_and_preserves_tenor_option_balance():
    # 10 issuers: 2 heavy issuers with 400 bonds each, 8 small issuers with 20 bonds each (total 960 -> target 400)
    bonds = []
    for idx in range(400):
        bonds.append({
            "code": f"H1_{idx}.IB", "issuer": "多券主体A", "market": "IB",
            "maturity_date": ["2027-06-01", "2028-12-01", "2030-12-01", "2035-12-01"][idx % 4],
            "is_callable": idx % 2, "is_perpetual": 0,
        })
        bonds.append({
            "code": f"H2_{idx}.SH", "issuer": "多券主体B", "market": "SH",
            "maturity_date": ["2027-06-01", "2028-12-01", "2030-12-01", "2035-12-01"][idx % 4],
            "is_callable": 0, "is_perpetual": idx % 2,
        })
    for i in range(8):
        for j in range(20):
            bonds.append({
                "code": f"S{i}_{j}.IB", "issuer": f"小主体{i}", "market": "IB",
                "maturity_date": "2029-06-01", "is_callable": j % 2, "is_perpetual": 0,
            })
    selected = select_balanced_subset(bonds, target_count=400, as_of="2026-12-06")
    assert 380 <= len(selected) <= 420
    # All 8 small issuers must remain represented
    issuers = {b["issuer"] for b in selected}
    assert len(issuers) == 10
    # Heavy issuers were trimmed down rather than dominating 100%
    h1_count = sum(1 for b in selected if b["issuer"] == "多券主体A")
    assert h1_count < 200

def test_admin_token_store_7_day_ttl_and_daily_online_check(tmp_path):
    store = AdminTokenStore(tmp_path / "admin_session.json")
    now = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
    store.save(token="tok_v1", expires_at=now + timedelta(days=7), checked_at=now)
    assert store.needs_online_check(now=now + timedelta(hours=2)) is False
    assert store.needs_online_check(now=now + timedelta(hours=25)) is True
    # After 7 days -> expired
    assert store.is_valid_locally(now=now + timedelta(days=8)) is False

def test_compute_cloud_diff_identifies_add_incremental_skip_remove():
    local_sel = [
        {"code": "A.IB", "target_start": "2024-01-01", "target_end": "2026-12-01"},
        {"code": "B.IB", "target_start": "2024-01-01", "target_end": "2026-12-01"},
        {"code": "C.IB", "target_start": "2024-01-01", "target_end": "2026-11-01"},
    ]
    cloud_state = {
        "A.IB": ("2024-01-01", "2026-11-26"),
        "C.IB": ("2024-01-01", "2026-11-01"),
        "OLD.IB": ("2024-01-01", "2026-11-01"),
    }
    diff = compute_cloud_diff(local_sel, cloud_state)
    assert diff["add"] == ["B.IB"]
    assert diff["incremental"] == ["A.IB"]
    assert diff["skip"] == ["C.IB"]
    assert diff["remove"] == ["OLD.IB"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/backend/test_cloud_sync.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `supabase/migrations/001_init.sql`, `supabase/functions/admin-sync/index.ts`, `backend/cloud_sync.py`, `backend/deploy_supabase.py`**

- `supabase/migrations/001_init.sql`:
  - Creates the 9 public read-only tables (`bonds`, `dm_trades`, `dm_valuations`, `daily_market`, `historical_outstanding`, `trading_calendar`, `curve_registry`, `curve_nodes`) with `ENABLE ROW LEVEL SECURITY` and `CREATE POLICY "public_read" ON ... FOR SELECT TO anon USING (true);` (zero write policies for `anon`).
  - Creates private `admin_config(id INT PRIMARY KEY DEFAULT 1, passcode TEXT NOT NULL, passcode_version INT NOT NULL DEFAULT 1, updated_at TIMESTAMPTZ DEFAULT now())` with `ENABLE ROW LEVEL SECURITY` and **zero** policies (only `service_role` in Edge Function can access). Also adds a Postgres trigger that automatically increments `passcode_version` whenever you edit `passcode` in Supabase Table Editor!
- `supabase/functions/admin-sync/index.ts`:
  - Deno Edge Function handling `action: "verify" | "check" | "status" | "sync"`.
  - Uses `SUPABASE_SERVICE_ROLE_KEY` (automatically injected by Supabase Edge Runtime) to read `admin_config`.
  - Issues HMAC-SHA256 token containing `{exp: now + 7d, ver: passcode_version}` signed with server-side secret derived from `service_role` + `passcode`.
  - Every `check`, `status`, and `sync` call re-reads `admin_config.passcode_version` & `passcode`; if you changed the passcode in Supabase dashboard, token verification immediately returns `401 PASSCODE_CHANGED`.
- `backend/deploy_supabase.py`:
  - Uses `SUPABASE_ACCESS_TOKEN` + project ref extracted from `SUPABASE_URL` (`ofpjgtarznbelbsjfrmv`) to execute `001_init.sql` via Supabase Management API (`/v1/projects/{ref}/database/query`) and deploy `admin-sync` via `npx --yes supabase functions deploy admin-sync --project-ref ofpjgtarznbelbsjfrmv --no-verify-jwt`.
- `backend/cloud_sync.py`:
  - Implements `select_balanced_subset` (target ~800 bonds from 1,141, trimming heavy issuers proportionally while keeping tenor `<1Y/1-3Y/3-5Y/5Y+` × callable/perpetual/plain balanced), `AdminTokenStore` (7-day TTL + daily & startup online check), `compute_cloud_diff`, and batched HTTP sync to `admin-sync` Edge Function (including `trading_calendar`, `curve_registry`, `curve_nodes`).

- [ ] **Step 4: Run unit tests & deploy live Supabase schema + Edge Function**

Run: `pytest tests/backend/test_cloud_sync.py -v`
Expected: PASS
Then run: `python -m backend.deploy_supabase`
Expected: Schema applied, `admin-sync` Edge Function live, smoke-tested `verify` + `check` + `status` returning HTTP 200.

---

### Task 8: 本地 FastAPI 完整路由与集成测试

**依赖**：Task 1–7

**Files:**
- Create: `backend/server.py`
- Create: `backend/routers/__init__.py`
- Create: `backend/routers/observatory.py`
- Create: `backend/routers/dataset.py`
- Create: `backend/routers/imports.py`
- Create: `backend/routers/settings.py`
- Create: `backend/routers/admin.py`
- Test: `tests/backend/test_api_integration.py`

- [ ] **Step 1: Write the failing test (`tests/backend/test_api_integration.py`)**

```python
from fastapi.testclient import TestClient
from backend.server import create_app
from backend.db import init_db

def test_health_observatory_dataset_and_admin_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("BOND_OBSERVATORY_HOME", str(tmp_path))
    conn = init_db(tmp_path / "store" / "observatory_v2.sqlite")
    conn.execute(
        "INSERT INTO bonds(code, name, issuer, market, maturity_date) VALUES (?,?,?,?,?)",
        ("232680045.IB", "23建发MTN005", "厦门建发", "IB", "2028-10-30"),
    )
    conn.commit()
    conn.close()

    client = TestClient(create_app())
    assert client.get("/api/health").status_code == 200

    cat = client.get("/api/observatory/catalog").json()
    assert any(b["id"] == "232680045.IB" for b in cat["catalog"])

    ds = client.get("/api/dataset/bonds?q=建发").json()
    assert ds["total"] == 1
    # Ordinary dataset response must NEVER leak admin/cloud selection tags
    assert "cloud_selected" not in ds["items"][0]

    # Admin endpoints must reject unauthenticated calls with 401
    assert client.get("/api/admin/status").status_code == 401
    assert client.post("/api/admin/sync").status_code == 401
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/backend/test_api_integration.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `backend/server.py` and `backend/routers/*.py`**

- `/api/observatory/catalog`, `/api/observatory/liquidity`, `/api/observatory/selection`: returns the exact data contract consumed by `site/app/src/content/shared/observatory/Observatory.jsx` & `PublicConfig.jsx` (including `isApproxOutstanding` / `missingInterbankVolume` flags for the L1 banner).
- `/api/dataset/*`: paginated bond list, 5 raw detail tabs, CSV/Excel export, delete bond or date range. Zero cloud/admin fields.
- `/api/import/*`: issuer search, issuer bonds, paste resolve, plan preview (summary + duration/volume + warning + per-bond gap), start/resume/retry/discard, active plan status, curve update, Wind-gap template download/validate/commit.
- `/api/settings/*`: DM credentials save & connection test, Wind status probe, DB path & size readout.
- `/api/admin/*`: completely separate router requiring valid 7-day token verified against Supabase Edge Function (`unlock`, `check`, `logout`, `status`, `selection`, `init-balanced`, `diff`, `sync`).
- `/api/health`, `/api/shutdown`: Phase 2 Tauri Sidecar lifecycle endpoints.

- [ ] **Step 4: Run full backend test suite**

Run: `pytest tests/backend/ -v`
Expected: ALL PASS

---

## Phase B：单代码库前端重构、双皮肤与新模块实现（对照线稿 v3 L1/L2/L3，非 TDD）

> **执行原则**：前端与视觉部分不强制 TDD，直接复用现有 `site/app/src/content/shared/observatory/` 看板组件与图表逻辑，严格遵守 `docs/superpowers/specs/2026-12-06-local-cloud-architecture-design.md` 与 `docs/superpowers/specs/2026-12-06-ui-wireframe-v3.html` 的 **L1 / L2 / L3** 参考等级，并完整支持 **双皮肤切换（`claude-paper` ↔ `codex-crisp`）**。

### Task 9: 前端工程去 ChatGPT 化、双模式构建与双皮肤主题系统

**依赖**：Task 8（确定 `/api/observatory/*` 契约）

**Files:**
- Modify: `site/app/package.json`
- Modify: `site/app/vite.config.js`
- Create: `site/app/src/styles/themes.css`
- Create: `site/app/src/theme/ThemeContext.jsx`
- Create: `site/app/src/providers/localApiProvider.js`
- Create: `site/app/src/providers/supabaseProvider.js`
- Create: `site/app/src/providers/createDataProvider.js`

- [ ] **Step 1: 清理构建配置与 ChatGPT 依赖**
  - 在 `site/app/package.json` 新增 `@supabase/supabase-js`，增加脚本：
    - `"build:local": "vite build --mode local --outDir ../../dist-local"`
    - `"build:cloud": "vite build --mode cloud --outDir ../../dist-cloud"`
  - 移除 `prebuild` 中的 `verify-protected-runtime.mjs` 及 `vite.config.js` 中 `CODEX_SESSION_ID` / `data-app-snapshot-sha256` / `vite-plugin-singlefile` 绑定（改为标准可缓存多文件 SPA 构建，首屏更快且彻底去除 ChatGPT 标识）。
  - 在 `site/app/` 运行 `npm install`。

- [ ] **Step 2: 实现 L1 双皮肤系统 (`themes.css` + `ThemeContext.jsx`)**
  - 通过 `<html data-theme="claude-paper | codex-crisp">` 切换全站 CSS Variables，偏好存入 `localStorage('bo_theme')`：
    - **`claude-paper`（默认 · 暖陶纸质液态玻璃风）**：`--bg-base: #f6f3ec` 叠加淡暖陶/雾蓝环境光晕、半透明磨砂玻璃侧栏与卡片（`backdrop-filter: blur(18px)` + 白色内高光）、暖陶橙主强调色 `#d97757`、衬线一级标题、严格 `tabular-nums`。
    - **`codex-crisp`（Codex 纯净亮白扁平风）**：对照用户提供的 Codex 桌面端截图——纯白主画布 `#ffffff`、极浅中性冷灰侧栏 `#f7f7f8`、极细 `1px` 分割线 `rgba(0,0,0,0.08)`、纯白扁平卡片（无磨砂与厚重阴影）、清澈蓝白主按钮 `#2563eb`（白字，悬停 `#1d4ed8`）+ 克制晴空蓝强调、清爽无衬线标题、严格 `tabular-nums`。
  - 提供全局 `<ThemeSwitcher />` 分段滑块（`暖陶纸质` / `Codex 亮白`），本地版与云端版均可一键实时切换。

- [ ] **Step 3: 实现双模式 `DataProvider`**
  - `localApiProvider.js`：读取 `window.__API_BASE_URL__ || ''`（预埋二期 Tauri 动态端口），调 `/api/observatory/catalog`、`/api/observatory/liquidity`、`/api/observatory/selection`，返回与原 `shardAdapter.js` 完全一致的数据结构。
  - `supabaseProvider.js`：使用 `VITE_SUPABASE_URL` + `VITE_SUPABASE_ANON_KEY` 只读查询 Supabase 9 张公开表，返回完全一致的数据结构。
  - `createDataProvider.js`：编译期按 `import.meta.env.VITE_APP_MODE === 'cloud'` 选择实现，确保 `cloud` 构建产物零本地 API 与管理员代码。

---

### Task 10: 本地/云端应用外壳与现有分析看板集成

**依赖**：Task 9

**Files:**
- Modify: `site/app/src/main.jsx`
- Modify: `site/app/src/App.jsx`
- Create: `site/app/src/pages/DashboardPage.jsx`
- Modify: `site/app/src/content/dashboard/DashboardContent.jsx`（移除 `useDataApp()` 强依赖，改为接收 `provider` prop）

- [ ] **Step 1: 重构 `App.jsx` 双模式布局外壳**
  - `cloud` 模式：无左侧栏，仅展示极简顶部品牌条（无 ChatGPT 标识）+ 右上角双皮肤切换 + Supabase 精选池状态点，直接进入 `DashboardPage`。
  - `local` 模式：左侧导航栏（`分析看板`、`数据导入`、`数据集浏览器`、`设置`；仅当管理员在线复验通过时底部才渲染独立的 `云端发布控制台` 入口）+ 底部 DM/Wind 状态点与皮肤快速切换。启动时若存在本地 7 天凭证且距上次在线检查 ≥ 24 小时（或刚启动），自动调 `/api/admin/check`，若口令已变更立即清除凭证并隐藏入口。
- [ ] **Step 2: 接入 `DashboardPage.jsx`**
  - 复用现有 `DashboardContent` 中的 `公共配置 / 行情比较 / 筹码分布` 及 `Observatory.jsx`、`PublicConfig.jsx`、`ChipsPanel.jsx`、`ComparePanel.jsx`，并套用 L1 双皮肤 Token。
  - 当所选债券包含 DM 发行规模近似存量或缺少银行间量价时，在看板顶部展示 L1 简洁口径提示条。

---

### Task 11: 数据导入向导（4 步闭环 + 执行前总览预估 + 断点续传 + 模板补数）

**依赖**：Task 8, Task 10

**Files:**
- Create: `site/app/src/pages/ImportWizardPage.jsx`
- Create: `site/app/src/components/TemplatePatchModal.jsx`

- [ ] **Step 1: L1 顶部持久化断点续传横幅**
  - 页面加载时查询 `/api/import/plan/active`；若存在未完成方案，顶部常驻显示已完成/总计进度与一键按钮：**继续断点续传** / **仅重试失败项** / **放弃方案**。
- [ ] **Step 2: 四步导入闭环（对照线稿 v3）**
  - **Step 1（圈定名单）**：分段切换「按发行人实时搜索」与「批量粘贴代码/简称」，同屏复用现有债券篮子排序筛选维度（成交量倒序、成交天数倒序、指定日期剩余期限、存续状态、市场、债种）并展示本地已有收录区间。
  - **Step 2（设定周期）**：快捷周期（近 1 年 / 近 3 年 / 存续全周期）+ 自定义起止日期 + 是否跳过 Wind 开关。
  - **Step 3（L1 强约束 · 执行前汇总与耗时/体量预估）**：展示汇总卡片（需拉取总券数：全新/增量/跳过、预估增量行数与库容、预估总耗时）；当 `large_batch_warning` 为真时弹出体量风险预警条；下方展示逐券缺口明细表并允许临时勾选移出个别券。
  - **Step 4（持久化执行）**：点击“保存方案并开始提取”后实时轮询进度与日志，支持暂停/续传与失败重试。
- [ ] **Step 3: 同页辅助工具区**
  - 一键更新中债基准曲线与交易日历；`TemplatePatchModal.jsx` 实现下载标准模板 → 上传 Excel → 展示格式与完整度校验报告 → 确认入库。

---

### Task 12: 数据集浏览器（普通用户纯净版）与设置页（含管理员解锁）

**依赖**：Task 8, Task 10

**Files:**
- Create: `site/app/src/pages/DatasetBrowserPage.jsx`
- Create: `site/app/src/pages/SettingsPage.jsx`

- [ ] **Step 1: 实现 `DatasetBrowserPage.jsx`（L1 权限隔离）**
  - 按代码/简称、发行人、市场、债种、数据口径（Wind 精确 / DM 近似 / 缺失银行间量价）筛选与分页。
  - 点击任意债券展开 5 个原始数据 Tab（基本要素、每日估值、逐笔成交、每日量价、历史存量，含来源标记），支持导出 CSV/Excel 及删除整只券或指定日期段（二次确认）。
  - **严格禁令**：本页面绝不出现任何“云端精选”标签、复选框或同步按钮。
- [ ] **Step 2: 实现 `SettingsPage.jsx`**
  - DM 账号密码配置（仅存本地）与测试连接按钮；Wind 插件自动检测状态展示（Windows COM / macOS AppleScript / 降级模式）；双皮肤切换与默认皮肤设置；本地 SQLite 路径与库容展示。
  - 页面底部独立的“管理员解锁”卡片：输入口令 → 调 `/api/admin/unlock` → 成功后在左侧栏解锁独立管理员控制台；若已解锁则显示 7 天剩余有效期、上次在线校验时间与一键“退出管理员模式”。

---

### Task 13: 独立管理员云端发布控制台（仅解锁后动态挂载）

**依赖**：Task 8, Task 10

**Files:**
- Create: `site/app/src/admin/AdminCloudConsole.jsx`

- [ ] **Step 1: L1 云端样本分布透视图（Distribution Pivot）**
  - 横向比例条展示云端精选池结构：**剩余期限分档（<1Y / 1-3Y / 3-5Y / 5Y+）**、**含权属性（不含权 / 永续 / 可回售赎回）**、**市场分布（银行间/交易所）**、覆盖发行人数，以及 Supabase 500 MB 免费额度进度条与安全/预警提示。
- [ ] **Step 2: 云端精选券池浏览器与均衡初始化**
  - 复用数据集浏览器表格样式，检索并分页查看云端池中每一只债券的**云端已覆盖区间**、**本地最新区间**和同步状态（`已对齐` / `待增量补推` / `新增待上传` / `已移出待清理`）。
  - 提供“一键均衡初始化约 800 只样本”、从本地库挑入/勾选移出债券、设定目标云端日期区间。
- [ ] **Step 3: 两级自动对齐与一键增量同步**
  - 展示本地缺口预检（若有缺口提示一键去本地补齐）+ 云端差异预览（新增/增量、交易日历与中债曲线更新、跳过、待清理），确认后一键执行并实时展示同步结果。

---

## Phase C：一键启动交付、自动化 E2E、视觉子代理验收与云端部署

### Task 14: 跨平台一键启动脚本与本地正式库构建

**依赖**：Phase A + Phase B 完成

**Files:**
- Create: `backend/launcher.py`
- Create: `启动本地版.cmd`
- Create: `启动本地版.command`

- [ ] **Step 1: 编写 `backend/launcher.py` 与 Win/Mac 一键启动脚本**
  - `backend/launcher.py`：检查 `dist-local/`，自动寻找空闲端口（优先 8788），启动 FastAPI 并自动用系统默认浏览器打开 `http://127.0.0.1:{port}`，支持 Ctrl+C 优雅退出。
  - `启动本地版.cmd`（Windows 双击即用）与 `启动本地版.command`（macOS 双击即用，`chmod +x` 提示）。
- [ ] **Step 2: 构建双模式前端产物并验证物理裁剪**
  - 在 `site/app/` 运行：`npm run build:local` 与 `npm run build:cloud`。
  - 核查 `dist-cloud/`：grep 确认零 `AdminCloudConsole`、零 `/api/admin`、零 `chatgpt.site` 残留。
- [ ] **Step 3: 执行 1,141 只债券全量正式迁移**
  - 运行：`python -m backend.migrate_release`
  - 确认 `data/store/observatory_v2.sqlite` 生成成功、体积 < 300 MB，9 张表行数与原发布包一致。

---

### Task 15: 端到端自动化测试（Playwright E2E）

**依赖**：Task 14

**Files:**
- Create: `tests/e2e/test_local_and_cloud.spec.mjs`

- [ ] **Step 1: 编写覆盖本地版 + 管理员链路 + 云端版的 Playwright E2E 脚本**
  - 用例 1（本地普通用户）：启动本地服务 → 验证分析看板加载真实迁移数据（`公共配置/行情比较/筹码分布`均渲染无报错）→ 切换皮肤 `claude-paper` ↔ `codex-crisp` 并验证 `data-theme` 与刷新持久化 → 核查全站无 ChatGPT 标识、数据集浏览器无云端标签。
  - 用例 2（数据导入与断点续传）：模拟导入向导 4 步流 → 验证第 3 步汇总卡片与耗时/体量预估显示 → 模拟中断任务 → 刷新页面验证顶部断点续传横幅可见且可点击继续/放弃。
  - 用例 3（管理员解耦与口令失效）：设置页输入错误口令被拒 → 输入正确口令解锁 → 进入独立云端控制台验证分布透视图与云端券池列表 → 模拟云端口令变更后触发 `/api/admin/check` → 验证管理员控制台立即自动隐藏禁用。
  - 用例 4（云端公开版）：托管 `dist-cloud/` → 验证无左侧栏、无任何管理入口、只读加载 Supabase 真实数据、双皮肤切换正常。
- [ ] **Step 2: 运行全量后端测试 + E2E 自动化测试**
  - 运行：`pytest tests/backend/ -v`
  - 运行：`node tests/e2e/test_local_and_cloud.spec.mjs`
  - 预期：全部通过，截图保存至 `.work/e2e-screenshots/` 供 Task 16 视觉验收。

---

### Task 16: 视觉专员子代理验收（`ui-worker`）与云端正式部署

**依赖**：Task 15

- [ ] **Step 1: 派发独立 `ui-worker` 子代理执行视觉验收**
  - 将 `.work/e2e-screenshots/` 中以下 6 组真实运行截图交由 `ui-worker` 逐项对照 `docs/superpowers/specs/2026-12-06-ui-wireframe-v3.html`（L1/L2/L3 标准）及用户提供的 Codex 桌面端参考图进行视觉审查：
    1. 本地版分析看板（`claude-paper` 暖陶液态玻璃风 & `codex-crisp` 纯净亮白风）
    2. 数据导入向导（含第 3 步总览预估页与顶部断点续传横幅）
    3. 数据集浏览器（确认纯净无管理员/云端元素）
    4. 设置页（确认 DM/Wind 状态与底部解锁入口）
    5. 独立管理员云端控制台（确认分布透视图与云端券池浏览器）
    6. 云端公开版（确认无左侧栏、无 ChatGPT 标识、双皮肤正常）
  - 若 `ui-worker` 指出任何 L1 视觉或布局偏差，修复后重新截图复验直至通过。
- [ ] **Step 2: 云端精选数据初始化与 Supabase 真实同步**
  - 在管理员模式下执行均衡抽样初始化（1,141 → 约 800 只，按多券主体抽减 × 期限 × 含权均衡），执行一键增量同步将约 800 只精选债券 + 交易日历 + 中债基准曲线写入线上 Supabase，核查数据库占用远低于 500 MB 上限。
- [ ] **Step 3: 部署云端公开版至 Cloudflare Pages**
  - 运行：`npx.cmd --yes wrangler@4.160.1 pages deploy "dist-cloud" --project-name bond-observatory --branch main`
  - 验证线上 `https://bond-observatory.pages.dev/` 可正常只读访问、图表渲染正常、双皮肤切换正常。
- [ ] **Step 4: 输出最终交付物与用户手工验收清单**
  - 交付可用的本地一键启动版（`启动本地版.cmd` / `启动本地版.command` + 已迁移 1,141 只券的 `observatory_v2.sqlite`）及已部署的线上网址，并附上简明的手工验收步骤供用户做最终总验收。

---

## 计划自检（Spec Coverage & Consistency Check）
- **Spec 100% 覆盖**：瘦身 SQLite + 1,141 只券无损迁移（Task 1–2）、零 Playwright 原生 CDP DM + 风控弹窗（Task 3）、Win COM + Mac AppleScript Wind 适配器 + 无 Wind 降级（Task 4）、中债曲线 + Wind 缺口模板校验导入（Task 5）、导入 4 步闭环 + 第 3 步耗时/体量预估 + 持久化断点续传（Task 6, 11）、Supabase 只读 RLS + 私有表口令 + 7 天凭证每日复验 + 自动部署 Edge Function + 约 800 只均衡抽样（Task 7, 13, 16）、单代码库双模式 + 去 ChatGPT 标识 + 双皮肤切换 `claude-paper`/`codex-crisp`（Task 9–10）、普通用户与管理员彻底解耦（Task 8, 12–13）、二期 Tauri 预埋（Task 1, 8, 9）、后端 TDD + 前端非 TDD + E2E + `ui-worker` 视觉验收 + 本地与云端双交付（Task 1–16）。
- **无占位符**：所有测试断言、文件路径、命令行、接口契约与验收标准均已明确写实。
