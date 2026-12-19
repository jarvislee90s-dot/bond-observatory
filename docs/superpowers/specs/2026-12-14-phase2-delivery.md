# 阶段二交付说明：本机 DM 与 Wind 采集（2026-12-14）

依据 [`plan-phase2-data-ingestion.md`](../plans/plan-phase2-data-ingestion.md)。本轮同时完成 §0.1 一期遗留定向修订。

**重要范围声明**：本轮的自动化验收全部使用黄金库副本、临时 `BOND_OBS_DATA_DIR` 与**离线假 DM 源**（`BOND_OBS_OFFLINE_SOURCE=1`，仅在 E2E 环境启用，响应中带 `offline_source: true`）。**真实 DM 账号与真实 Wind/Excel 采集未在本机验证**，见 §6。

## 1. 一期遗留修订（§0.1）

| 项 | 发现 | 修复 | 证据 |
|---|---|---|---|
| 存量口径 | `_coverage_batch` 仍用「有精确行即 exact」的二分判定，`hasApproxOutstanding` 只认 `approx` | 抽出唯一判定 `balance_precision(exact_rows, approx_rows)`，批量与单券共用；`hasApproxOutstanding` 改为「存在任意近似行」 | `test_mixed_balance_visible_in_directory`：经 `/api/dataset/bonds`、`/api/observatory/basket/query` 两条真实 HTTP 验证 `mixed / 1 / 1`，且 approx 筛选命中同一只券 |
| 日期边界 | `resetDates` 只校验券码与版本，缺表维度；切表未作废在途请求 | 加 `activeSheetRef` + `onSheetChange`，切表即递增请求序号；上下文不匹配直接丢弃 | `a held full-range response from the previous sheet cannot change the new sheet dates` |
| 公共参考表 | 各表日期草稿/边界未真正独立；`setFacet` 会丢失 `draft/dates` 导致崩溃 | 每表保存 `{page, facet, draft, dates}`，`setFacet` 展开旧状态 | `public tables use their own real date bounds and curve registry is date-free` |
| 真实筛选导出 | 已有 `query_basket_codes` 与截断保护 | 保留；50k 库断言 API 券码数 = 文件行数 = 50,000 | `SCOPE_50K_EVIDENCE={"library":50000,"apiCodes":50000,"fileRows":50000}` |

## 2. 阶段二实现（Task 2.1～2.6）

### Task 2.1 Provider 底座 + 缺口规划 + 中债曲线

- `backend/app/providers/base.py`：`NormalizedBatch`（9 表分槽 + 日历槽、拒绝 NaN/Infinity、拒绝未知槽）、`BaseProvider.fetch()` 强制 TET 顺序、`ProviderRegistry`（重名拒绝、健康汇总）。
- `backend/app/providers/gap_planner.py`：`compute_bond_gap()` + `estimate_plan()`。三态规则：`OK`/`NO_TRADE` 仅豁免当天；`is_approx=0` 才算精确；DM 缺口以 `dm_valuations` 为主标尺；区间按发行/到期日裁剪；日历未覆盖时回退工作日并在文档注明。
- `backend/app/providers/chinabond_provider.py`：复用 `workflow/curve_chinabond.py` 的 `post` / `check_control` / TREE / QUERY 与 31 天规则（`split_windows`），不依赖 Wind。

### Task 2.2 DM 采集

- `dm_credentials.py`：本地加密存储（非明文、macOS/Linux `0600`、Windows 叠加 DPAPI），摘要永不返回密码/cookie。实测：文件权限 `0600`，密文中不含明文密码。
- `dm_cdp.py`：**标准库实现的 RFC6455 WebSocket CDP 客户端**（不引入 playwright/selenium/websocket-client），复用 `browser_bootstrap` 的启动参数（独立 `--user-data-dir`、随机空闲端口、host-resolver-rules）；无头表单填充 `#inputUsername/#inputPassword/#approve-privacy`；遇验证码抛 `DMAuthRequiredError(reason=CAPTCHA_CHALLENGE)` 并可切可见窗口。
- `dm_provider.py`：复用 `signing.py`（MD5 签名）、`client.py`、`collector.py`、`valuation.py`、`exact_bond`；`assign_dedup_hashes` 生成幂等去重键；交易所市场自动聚合日表；`DM_ONLY` 生成 `is_approx=1` 的近似存量。

### Task 2.3 Wind 适配

- `wind_provider.py`：三驱动探测（`win_com` / `mac_applescript` / `none`）；复用 `wind_excel_fetch/core.py` 的 `METRICS`/`formulas`；OK/NO_TRADE/未查三态输出；`b_dq_amount` 元→万元换算常量在映射中显式声明；无驱动时抛 `WindUnavailableError` 由上层降级。

### Task 2.4 / 2.5 导入引擎与路由

- `services/import_engine.py`：单活锁（DRAFT 也占用，避免并发向导）、逐券单事务（业务行 + item 状态 + 计数同提交）、明确的重复主键跳过（**不吞 NOT NULL/CHECK 错误**）、暂停/恢复/放弃/仅重试失败项、完成判定（有失败则停 `PAUSED_USER` 持锁）。
- `routers/import_routes.py`：`/api/import/estimate|plans|plans/active|.../{start,pause,resume,retry-failed,abandon,execute}`、`/api/settings/dm|wind|providers`、`/api/settings/dm/credentials|test`。

### Task 2.6 前端

- `pages/ImportPage.jsx` + `pages/import/import.css`：四步向导（选券 → 配置 → 只读预估 → 持久化执行），单活横幅（继续/放弃），暂停、仅重试失败项、进度条与逐券状态表、执行日志。
- `pages/SettingsPage.jsx`：DM 账号卡（保存/测试/清除，不回显密码）、Wind 驱动卡、三态状态标签。

## 3. DM_ONLY 实际运行对账

隔离黄金副本 + 离线假源（真实引擎、真实 SQLite），两券 × 2026-12-01～12-05：

| 表 | 运行前 | 首次运行后 | 二次运行后 | Δ首次 | Δ二次 |
|---|---:|---:|---:|---:|---:|
| bonds | 24 | 24 | 24 | 0 | 0 |
| dm_valuations | 2224 | 2228 | 2228 | **+4** | 0 |
| dm_trades | 8399 | 8403 | 8403 | **+4** | 0 |
| dm_exchange_daily | 133 | 135 | 135 | **+2** | 0 |
| wind_interbank_daily | 5095 | 5095 | 5095 | 0（DM_ONLY） | 0 |
| historical_outstanding | 6718 | 6722 | 6722 | **+4**（`is_approx=1`） | 0 |
| market_calendar / curve_registry / benchmark_curves | 4380 / 11 / 5332 | 不变 | 不变 | 0 | 0 |

二次运行全部 Δ=0 → **幂等成立**。近似存量 5 行、精确存量 6717 行（近似仅本次新增）。

## 4. 测试结果

| 项目 | 结果 |
|---|---|
| 后端 pytest（排除旧 `test_site.py`） | **129 passed / 3 skipped** |
| 前端单测 | 97 passed |
| 主 E2E | **41 passed** |
| 压测 E2E | 6 passed |
| 双构建 + 产物隔离 | PASS |
| Rust 测试 | PASS |
| 正式包三次启停 | PASS（每次 exit 0 / health ok / 24 券 / 0 残留 sidecar） |
| **一期总检（未用 `--skip-desktop`）** | **PASS，12/12，无 SKIP** |

二期新增测试：
- `tests/backend/test_providers_base_and_gap.py`（10）：TET 顺序、NaN 拒绝、槽独立、注册表、缺口三态、发行日裁剪、31 天切窗、中债无 Wind 依赖
- `tests/backend/test_import_engine.py`（6）：单活冲突、逐券原子+幂等、完整性错误回滚、暂停/恢复/完成、失败持锁、近似被精确覆盖
- `tests/backend/test_dm_only_end_to_end.py`（3）：DM_ONLY 全链路与数量对账、验证码暂停后断点续传、仅重试失败项
- `tests/e2e/phase2-import-wizard.spec.mjs`（4）：向导全流程真实写库、单活/放弃、设置卡无泄漏、双主题
- `tests/e2e/phase2-screenshots.spec.mjs`：6 张双主题截图

## 5. 产物与截图

| 产物 | 路径 / 校验 |
|---|---|
| .app | `/Users/jarvis/Documents/Github/bond-obsevatory/src-tauri/target/release/bundle/macos/Bond Observatory.app`（25.90 MiB） |
| DMG | `/Users/jarvis/Documents/Github/bond-obsevatory/src-tauri/target/release/bundle/dmg/Bond Observatory_2.0.0_aarch64.dmg`（21.76 MiB，sha256 `e25ff1bfe509ceee00336c7b…`） |
| 签名 | `.app` 与 DMG 内 `.app` 均 `codesign --verify --deep --strict` 通过 |

截图（`docs/superpowers/acceptance-screenshots/`）：`30` 步骤1、`31` 步骤2、`32` 步骤3 预估、`33`/`34` 步骤4 执行双主题、`35`/`36` 设置页双主题。

## 6. 尚未验证 / 环境受限（不得视为通过）

1. **真实 DM 采集未验证**：本机无授权账号；`login_headless` 的表单选择器与 cookie 抓取只经过离线单测与代码审查，未对真实登录页运行。验证码/风控的人工接管路径未实机触发。
2. **真实 Wind 采集未验证**：本机未安装 Wind/Excel 插件；`win_com` 与 `mac_applescript` 驱动仅实现与探测，未实机取数。`b_dq_amount` 换算未与真实返回比对。
3. **DM_WIND 全链路**：离线环境无 Wind 驱动，`DM_WIND` 实际走「无 Wind 降级」分支（记录 `checkpoint.wind = unavailable`），完整双源闭环未验。
4. **历史补数与近似→精确升级**：引擎与规划器已实现并有单测（精确覆盖近似），但无真实 Wind 数据驱动端到端。
5. **Wind 缺口模板补数抽屉**：本期实现了规划器与校验所需的券存在性前提，但上传预检/拦截 UI 未在向导中交付（计划 Task 2.6 的独立抽屉），仍待补。
6. **Windows 与无 Python 净机**：未验证，不宣称通过。
7. **Apple 公证**：未做（无开发者证书）；结构与签名完整性已通过。

## 7. 人工复核

```bash
cd /Users/jarvis/Documents/Github/bond-obsevatory

# 后端（含二期）
.venv/bin/python -m pytest tests/backend -q

# 前端
cd site/app && npm test
npx playwright test --config=playwright.config.mjs
npx playwright test --config=playwright.stress.config.mjs

# 完整总检（含正式包三次启停，勿加 --skip-desktop）
cd ../.. && .venv/bin/python scripts/verify_phase1_acceptance.py \
  --app "$PWD/src-tauri/target/release/bundle/macos/Bond Observatory.app"
```

手工核对：

1. 数据导入 → 勾选两只券 → 下一步 → 填入 2026-12-01～2026-12-05 → 计算缺口并预估：应看到 INCREMENTAL 计数与逐券缺口。
2. 确认执行 → 开始执行：状态到 COMPLETED，逐券 DONE；切到数据集浏览器可立即看到新估值。
3. 新建第二个方案：第一个仍在 RUNNING 时应被拒（409 / 按钮禁用）；暂停后横幅显示「继续续传 / 放弃方案」。
4. 设置页：DM 账号保存后只显示脱敏用户名；密码框始终为空；Wind 卡显示真实驱动状态。
