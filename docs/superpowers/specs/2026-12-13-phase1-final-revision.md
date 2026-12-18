# 阶段一最终修订交付说明（2026-12-13 · 第二轮 Review 后）

对应 Review 结论与本轮修复范围。所有改动保留在工作区，未提交、未推送。

## 1. 逐项修复结论

### P0-01 数据包导出范围（已修复）

**问题**：筛选后选「全部券」时，前端把筛选后的总数显示为数量，却向后端传 `bond_codes=null`（全库），导致「全部券（2）」导出 24 只。

**修复**：
- 新增 `GET /api/dataset/export-scope`，一次返回 `filtered_codes` / `filtered_total` / `library_total`；抽屉的四个范围都由这一个后端查询驱动，标签与写入文件同源。
- 四范围明确区分：`已勾选债券（N）`、`当前页（N）`、`全部筛选结果（N）`、`本地全库（N，不受筛选影响）`。只有「本地全库」传 `null`。
- 抽屉内新增范围摘要行（`data-scope-summary`），导出成功后回显实际范围。
- 目录加载中禁用「当前页 / 全部筛选结果」，避免用旧页数据拼名单。

**真实文件对账**（`.tmp/export-reconcile/`，10 组 sqlite + xlsx 全部一致）：

| 范围 | 期望 | sqlite 实际 | xlsx 实际 |
|---|---:|---:|---:|
| 本地全库 | 24 | 24 | 24 |
| 搜索「万科」 | 2 | 2 | 2 |
| 市场 SZ | 5 | 5 | 5 |
| 空结果 | 0 | 0 | 0 |
| 跨券勾选（148438.SZ + 232680045.IB） | 2 | 2 | 2 |

自动化：`tests/e2e/phase1-export-scope.spec.mjs` 直接读取下载文件校验；`phase1-stress` 增加 50k 跨页勾选导出（结果文件仅含 2 只）。

### P0-02 数据口径（已修复）

**问题**：`coverageLabel` 用 `hasApproxOutstanding ? 'DM 近似' : 'Wind 精确'` 推导，把「没有近似记录」当成「存在精确记录」；232680045.IB 实际无任何存量记录却被标为「Wind 精确」。

**修复**（`backend/app/services/observatory_query.py`）：
- 存量口径独立判定为 `exact / approx / none`，输出 `balancePrecision`、`balanceExactRows`、`balanceApproxRows`、首末日期。
- 银行间量价独立判定为 `complete / gaps / not_collected / not_applicable`，输出 `windCoverage`、`windRows`、`missingWindInterbankDays`、`noTradeDays`、`windApplicable`。
- `NO_TRADE` 仅豁免当天（缺口 SQL 要求同日无 Wind 行），不豁免整券。
- 新增批量实现 `_coverage_batch`：每页 3 条集合查询替代每券 3 次往返，50k p95 从 133 ms 降到 **42.64 ms**。

前端（`DirectoryPanel.jsx`）拆成「历史存量口径」「银行间量价」两列；未知成交天数显示 `—`（有聚合行的真实 0 仍显示 0）。

黄金样本核验：

| 债券 | 存量口径 | 量价 | 成交天数 |
|---|---|---|---|
| 232680045.IB | 暂无存量记录（0 条） | 缺 27 日（含 3 天 NO_TRADE） | 0（窗口内 3 行，真实 0 天成交） |
| 232480007.IB | Wind 精确存量（471 条） | 缺 29 日 | 327 |
| 1428023.IB | 暂无存量记录 | 完整 | —（无聚合行） |
| 148438.SZ | Wind 精确存量 | 银行间量价不适用 | 6 |

截图：`docs/superpowers/acceptance-screenshots/23-coverage-two-dimensions.png`

### P1-02 取消本页 / 清空全部勾选（已修复）

- 数据集浏览器改为三个动作：`全选本页`（满页时显示「取消本页」）、`取消本页勾选`、`清空全部勾选（N）`。
- 「清空全部勾选」清空跨页待选名单，**不影响已应用名单**，直到再次点「应用选择」。
- 分析看板双栏保持原有左右独立规则。

自动化：`phase1-final-revision`「directory separates cancel-page from clear-all…」断言两点：待选归零、已应用工作簿不变。

### P1-01 重新应用保留查阅状态（已修复）

- 移除「已应用名单变化即 `setSheet('bonds')`」的事后 effect，改为在切券事件中判定：当前券仍在新名单 → 保留工作表/页码/已应用日期；当前券变化 → 回基本要素与第 1 页。
- 切券/切表/应用日期在同一事件内完成状态收敛，不再先按旧页码发请求。

自动化：`phase1-final-revision`「re-applying with another bond keeps the current sheet, page and applied dates」（逐笔第 2 页 + 窄日期窗口仍保留）。

### P1-03 日期草稿与全区间（已修复）

- 切表清除未应用草稿和错误，恢复实际生效范围。
- 非法日期：显示错误、保留原页码与原行、0 次新增查询（用例断言 `detailRequests === 0`）。
- 新增 `GET /api/dataset/table-bounds`；「全区间」取**当前业务表真实首末日期**，与日历取并集用于校验，不再被公共日历或 DM 估值边界截断。
- 工作簿底部显示「本表实际记录范围」。

实证：232680045.IB 的 Wind 行在 2026-01-04～01-06，估值在 2026-10-21～11-26；修复前「全区间」按日历查不到 Wind 记录，修复后「全区间」自动变为 2026-01-04 至 2026-01-06，3 行全部可见。

### P1-04 候选池旧结果误操作（已修复）

- 结果对象携带查询键；只有「查询键与当前筛选/页码一致 + 非加载 + 无错误」时才允许全选、勾选、移入。
- 加载期间显示状态提示，复选框与移入按钮禁用。

自动化：`phase1-stress`「candidate pool blocks select-all and move while a new page is still loading」。

### Item 8 基本要素纵向视图（已实现）

新增 `site/app/src/pages/dataset/BondFieldView.jsx`：字段名称 / 原始字段（可选）/ 值 / 单位，纵向阅读，空值 `—`、真实零值 `0`。截图：`24-workbook-basics-field-view.png`。

### Item 10 筹码滑块与日期草稿（已修复）

`WindowControl` 持有一份草稿，日期输入与两条滑块共同读写该草稿；应用动作才提交。日期端键入后拖动滑块不再覆盖尚未提交的输入。

### Item 11 多列冻结（已实现）

`DataTable` 支持 `freezeFields` 数组，按声明顺序计算偏移；目录宽窗冻结勾选+代码（窄窗收窄）、逐笔冻结成交日+成交时刻、公共表冻结对象+日期、冲突清单冻结债券代码+业务表+主键（含日期）。

### Item 12 控件统一（已处理）

行情比较的模式切换、导出按钮、逐笔明细按钮、量能应用/重置、基准日输入，以及筹码的单券/分组切换与增删组，全部接入共享控件类；量能基准日改为 ISO 文本输入，与其他日期控件一致。

### Item 14 五万券虚拟列表全选（已实现并通过）

`phase1-stress`「virtual picker select-all covers all 50 page members and moves the exact 50 codes」：候选总数 49,996（已扣默认 4 只），仅渲染 13 行，全选后移入恰好新增 50 只、全部唯一。

### Item 15 正式包诊断隔离（已调整）

- 应用侧任意脚本能力仍只存在于 `cfg(all(target_os="macos", debug_assertions))`，release 包不编译。
- `scripts/desktop_app_smoke.py` 的截图改为**外部 OS 截图**：按 pid 解析 CoreGraphics 窗口号，再 `screencapture -l`，不再依赖应用内自截图钩子。

### Item 16 正式包与完整总检（已完成）

- 重建 sidecar 与 Tauri release 包：
  - `/Users/jarvis/Documents/Github/bond-obsevatory/src-tauri/target/release/bundle/macos/Bond Observatory.app`（23.65 MiB）
  - `/Users/jarvis/Documents/Github/bond-obsevatory/src-tauri/target/release/bundle/dmg/Bond Observatory_2.0.0_aarch64.dmg`（19.51 MiB，sha256 `02d141fbe06281fd8d67…`）
- `scripts/verify_phase1_acceptance.py --app <app>`（**未使用** `--skip-desktop`）：**Overall: PASS**，12 项全 PASS，无 SKIP。
- 三次连续启动/退出：每次 `exit_code 0`、`health ok`、`bond_count 24`、`remaining_sidecars 0`；健康握手 2.2–4.2 s，退出 0.14–0.56 s。

## 2. 测试结果

| 项目 | 结果 |
| --- | --- |
| 前端单测 | 97 passed / 0 failed / 0 skipped |
| 本地构建 | PASS |
| 云端构建 | PASS |
| 构建产物隔离扫描 | 实际执行，PASS |
| 后端 pytest（排除旧 `test_site.py`） | 107 passed / 3 skipped |
| 主 E2E | 32 passed |
| 压测 E2E | 5 passed |
| Rust 测试 | PASS |
| 正式包三次启动 | PASS |
| 一期总检 | **PASS（含桌面，无 skip）** |

`tests/test_site.py` 仍因 `data/base/manifest.json`（gitignore 的旧发布数据）失败，属既有环境缺失，与本次改动无关。

## 3. 导出文件数量对账

见第 1 节 P0-01 表格；原始 JSON 与导出文件在 `.tmp/export-reconcile/`。

## 4. 关键截图

| 文件 | 内容 |
| --- | --- |
| `23-coverage-two-dimensions.png` | 存量口径与银行间量价两列独立显示 |
| `24-workbook-basics-field-view.png` | 基本要素纵向字段视图 |
| `25-export-four-scopes.png` | 导出抽屉四种范围与摘要 |
| `14-workbook-trades-scrolled-codex-crisp.png` | 逐笔多列冻结 + 固定表头 |
| `20-package-conflicts-frozen.png` | 冲突清单含日期的主键冻结 |
| `21/22-tauri-native-*.png` | 原生窗口 |

## 5. 人工复核步骤

```bash
cd /Users/jarvis/Documents/Github/bond-obsevatory

# 1) 全量验收（含正式包三次启动，不要加 --skip-desktop）
.venv/bin/python scripts/verify_phase1_acceptance.py \
  --app "$PWD/src-tauri/target/release/bundle/macos/Bond Observatory.app"

# 2) 单独复跑前端
cd site/app && npm test
npx playwright test --config=playwright.config.mjs
npx playwright test --config=playwright.stress.config.mjs
```

手工核对清单：

1. 数据集浏览器搜索「万科」→ 导出抽屉显示「全部筛选结果（2）」「本地全库（24，不受筛选影响）」；两种都导出，用 SQLite 工具数 `bonds` 行数。
2. 目录查看 `232680045.IB`：存量「暂无存量记录」、量价「缺银行间量价 27 日」；`232480007.IB`：「Wind 精确存量」+「缺 29 日」。
3. 勾选两只券 → 应用 → 切到逐笔第 2 页 → 回到目录追加第三只 → 再次应用：仍在逐笔第 2 页、日期不变。
4. 逐笔输入开始晚于结束 → 应用：仅提示错误，页码与行不变。
5. Wind 表点「全区间」：生效范围变为该表真实首末日期（232680045.IB 为 1 月 4–6 日）。
6. 基本要素页确认是纵向字段表，勾选「显示原始字段名」后出现字段名列。

## 6. 未完成 / 未验证

- **Windows 与无 Python 净机**：未验证，不能宣称通过。本轮仅在 macOS（darwin 27.0.0 arm64）完成打包与冒烟。
- 正式包为本地 ad-hoc 签名，未做公证（notarization）；分发到其他机器可能触发 Gatekeeper 提示。
- 阶段二采集、阶段三云端未开发（按范围）。
- `tests/test_site.py` 依赖的旧发布数据不在仓库，保持既有失败状态。
