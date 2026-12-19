# 阶段一 UI 专项交付说明（2026-12-13）

对应设计依据：[单券工作簿与界面控件设计规范](2026-12-13-bond-workbook-and-ui-design.md) 第 1～4 节、第 6 节验收清单。

本文记录本次实际改动、验收结果与复核步骤。所有改动保留在工作区，尚未提交 Git、未推送远端。

## 1. 改动内容与文件清单

### 1.1 数据集浏览器改为单券工作簿（方案 A）

| 文件 | 改动 |
| --- | --- |
| `site/app/src/pages/DatasetBrowserPage.jsx` | 重写为「目录 / 工作簿 / 删除」三区。新增 `pendingCodes`（待选）与 `appliedCodes`（已应用）双名单、`dateDraft` / `appliedRange` 双日期状态、`revision` 写后刷新计数；删除后按模式收敛名单与当前券。 |
| `site/app/src/pages/dataset/DirectoryPanel.jsx` | 新增。搜索、市场、口径筛选；全选本页 / 清空勾选（仅作用于当前页）；已勾选计数、跨页未在当前页提示；「选择已变更，尚未应用」状态；目录结果按查询键校验、加载期间禁用行操作；冻结勾选与代码；独立滚动区与分页器。 |
| `site/app/src/pages/dataset/WorkbookPanel.jsx` | 新增。六张固定工作表（真实 tab 语义 + 方向键）、逐券标签或可搜索切换器、按券/表/日期/页/revision 打键的响应守卫、切券/切表/应用日期原子回到第 1 页、市场不适用与市场未知两种说明、错误含券码与表名并可重试、原始字段名（含后端独有字段）与完整精度开关、导出本表 CSV、固定表头与按字段冻结日期列。 |
| `site/app/src/pages/dataset/PublicReferencePanel.jsx` | 新增。交易日历 / 曲线登记 / 基准曲线独立分页只读；每张表独立保存页码与筛选（市场值不会串成曲线编号），写后随 `revision` 重读，日期过滤与冻结识别列。 |
| `site/app/src/pages/dataset/dataset.css` | 新增。工作簿、债券标签、选择栏、删除区样式。 |
| `site/app/src/content/shared/workbook/workbookModel.js` | 新增。九表列定义（中文名+单位+原始字段）、市场适用性、日期过滤规则、空值与零值格式化、Wind/近似口径标签、区间草稿校验。 |
| `site/app/src/components/ui/DataTable.jsx`、`Pager.jsx` | 新增共享表格壳与分页器，供工作簿、公共表与阶段二复用。 |

取消原有「点券码直接打开明细」的第二条路径：勾选只改变待选，必须点「应用选择」进入工作簿。

### 1.2 固定表头、冻结列与独立滚动区

| 位置 | 处理 |
| --- | --- |
| 目录 | `data-freeze="field"`，冻结勾选框与代码（窄窗自动收窄，避免遮住数值区）；表头 `sticky`；分页器在滚动区外。 |
| 逐笔成交及其他时序表 | 按字段冻结 `trade_date`（成交日/日期），而非“第一列”；横向滚动后日期始终贴住滚动区左缘。 |
| 公共参考表 | 各表独立 `data-scroll-region`、固定表头、独立分页；分别冻结市场或曲线编号。 |
| 冲突清单 | 按字段冻结「债券代码」，业务表与双方值随滚动；展示总数与「前 50 条」截断说明。 |
| 逐笔明细（看板） | `TradeDetails.jsx` 改用同一表格壳，按字段冻结「日期」列，分页器外置。 |

冻结列使用不透明底色（选中行用 `--row-selected-solid` 实色）、1px 分隔线与外侧投影，横向滚动时既不会文字穿透，也不会与滚动列视觉粘连。

### 1.3 公共配置双栏交互恢复

`site/app/src/content/shared/observatory/BondPicker.jsx`：

- 左栏：全选本页（覆盖本页 50 只，不受虚拟渲染行数影响）、清空勾选，并显示「本页已勾选 N」。
- 右栏：全选本栏、清空勾选、已勾选计数、全选表头复选框（含半选态）。
- 「清空勾选」只清复选框，不改变分析篮；只有「移出 →」才更新成员。
- 保留导出已选、文件导入、粘贴导入、重名确认。

### 1.4 统一控件体系与双主题

- `site/app/src/styles/themes.css`：按语义拆分令牌——页面/卡片/下沉面、输入轮廓、表头、选中行、焦点环、禁用态、危险实底、状态标签；两套皮肤各给一套值，并保留旧变量名兼容。
- `site/app/src/styles/app.css`：统一按钮（主/次/危险/文字/小号）、输入与下拉、复选框（选中/半选/禁用）、滑动条、页签与分段选择器、表格与冻结列、分页器、状态标签与提示条、卡片与空态、抽屉与对话框。
- 修正：禁用主按钮改为中性底色（原为低透明度主色，对比度不足）；日期输入统一以 `YYYY-MM-DD` 文本录入，避免系统区域把显示改成 US 格式。

### 1.5 控件参照页

- `site/app/controls-reference.html` + `site/app/src/controls-reference.js`：独立页面，导入产品同一份 `themes.css` 与 `app.css`，覆盖颜色令牌、按钮各状态、输入/日期、复选框与滑动条、页签与分段、表格与固定表头、状态标签、卡片与空态、抽屉与对话框、窄窗。
- `site/app/vite.config.js`：本地构建增加该入口；云端构建仍只有 `index.cloud.html`，不把本地参照页带进云端产物。

### 1.6 原生窗口验证钩子（仅诊断）

`src-tauri/src/snapshot.rs`、`src-tauri/src/sidecar.rs`：在既有 `BOND_OBS_SELF_SCREENSHOT` 自截图基础上，支持可选的 `BOND_OBS_SNAPSHOT_SCRIPT`（先执行一段页面脚本，等待渲染后再截图）。仅在启动者显式设置环境变量时生效，不进入产品交互。

## 2. 第 6 节七项验收结果

| # | 验收条件 | 结果 | 证据 |
| --- | --- | --- | --- |
| 1 | 只查当前对象 | 通过 | `phase1-ui-special`「selection changes issue zero bond-detail requests until applied」；「applying two bonds loads only the first basic elements…」断言应用时仅 1 个明细请求且为第一只券的基本要素；清空后应用为 0 请求且工作簿回到空态。 |
| 2 | 状态不串用 | 通过 | 同文件「a delayed response for the previous bond cannot overwrite the current one」延迟首券响应后切券，等待超时后标题/说明仍属于新券；数据包「换文件 / 关闭抽屉 / 重新预检失败」由既有 `package-preview-delayed-swap` 覆盖。 |
| 3 | 原始数据可对账 | 通过 | `phase1-golden-reconciliation`：232680045.IB 的 1 月 4～6 日 3 行 NO_TRADE 三个量价列均为 `—`；每日估值 27 行且首尾为 2026-10-21 / 2026-11-26；全区间逐笔 CSV 1,549 条数据行；冲突样本 68 处、展示 50 行、主键含 `债券=… · 日期=…` 与双方值；另有独立 SQL 复核 27 / 1549 / 3。 |
| 4 | 长表可读 | 通过 | `phase1-ui-special`「fixed headers and frozen columns…」在 900px 窄窗断言表头 `position:sticky`、滚动后表头 y 不变、冻结日期列贴住滚动区左缘；双主题截图见 `14-workbook-trades-scrolled-codex-crisp.png`、`20-package-conflicts-frozen.png`。 |
| 5 | 全选范围正确 | 通过 | 压力用例 `phase1-stress.spec.mjs`「dataset select-all on the 50k catalog…」：五万券目录整页 50 行全选后选中 50、跨页累加 100 且提示 50 只不在当前页、应用后只加载当前 1 只；右栏全选由 `phase1-ui-special`「public config right column…」覆盖（清空勾选后成员仍为 4，移出后才变 0）。 |
| 6 | 控件一致 | 通过 | `controls-reference` 用例断言两皮肤主按钮底色不同且共用同一表格冻结规则；`phase1-observatory`「50-row basket, virtual DOM, dual theme…」验证切换皮肤后图表颜色变化且 SVG 导出固化为实际颜色；截图 17/18 为控件页双主题。 |
| 7 | 写后立即可见 | 通过 | `dataset-sidebar-count-refresh`：删除后不切页侧栏 24→23、重导入后回到 24；`phase1-ui-special`「a delete refreshes the current workbook without navigating」：区间删除后仍停留在数据集页，同一工作簿自动重读并显示 0 行与空态提示。 |

## 2.1 验收条件到测试的可追溯矩阵

| # | 验收条件 | 具体测试用例 | 关键断言 |
| --- | --- | --- | --- |
| 1 | 只查当前对象 | `phase1-ui-special`：`selection changes and date drafts never issue a bond-detail request`；`applying two bonds loads only the first basic elements…`；`paging then switching bond or worksheet requests only the target page 1 once` | 勾选/清空/筛选/编辑日期草稿期间明细请求为 0；应用两只券仅 1 个请求且是首券「基本要素」；第 3 页切券或切表只发 1 个 `page=1` 请求 |
| 2 | 状态不串用 | `phase1-ui-special`：`a delayed response for the previous bond cannot overwrite the current one`；`public tables keep their own filter and page across table switches`；`package-preview-delayed-swap` | 迟到的 A 响应释放后，B 的首行日期与页码不变；日历的 `market=IB` 不会被发成 `curve_id`；换文件后旧预览不复用 |
| 3 | 原始数据可对账 | `phase1-golden-reconciliation`（3 条） | 3 行 NO_TRADE 的三个量价列均为 `—`；估值 27 行，首尾 2026-10-21 / 2026-11-26；全区间逐笔 CSV 1,549 数据行；冲突 68 处/展示 50 行/主键含日期；另以只读 SQL 复核 27/1549/3 |
| 4 | 长表可读 | `phase1-ui-special`：`fixed headers and frozen columns stay in their own scroll regions` | 表头 `sticky` 且滚动后 y 不变；冻结列文本必须是 `YYYY-MM-DD`；冻结单元格贴住滚动区左缘且背景为不透明 `rgb(...)`；分页器不在滚动区内；公共表冻结「曲线编号」 |
| 5 | 全选范围正确 | `phase1-stress`：`dataset select-all on the 50k catalog…`；`phase1-ui-special`：`public config keeps the two columns independent` | 五万券目录整页 50 只全选、跨页累加 100 且提示 50 只不在当前页、应用后只加载 1 只且跨页后仍保留真实简称；右栏全选/清空不改变分析篮，左栏清空不影响右栏与其他页 |
| 6 | 控件一致 | `phase1-ui-special`：`control reference page renders both skins…`；`phase1-observatory`：`50-row basket, virtual DOM, dual theme and resolved SVG export` | 两皮肤主按钮底色不同、共用同一冻结规则；切皮后 SVG 网格线颜色改变且导出 SVG 不含 `var(--)` |
| 7 | 写后立即可见 | `dataset-sidebar-count-refresh`；`phase1-ui-special`：`the applied workbook refreshes in place after a range delete` | 删除后不切页侧栏 24→23、重导入回到 24；区间删除后仍停留数据集页，同一工作簿自动重读为 0 行并显示空态，且以原始行精确恢复数据库 |

## 3. 原网页功能对照

对照 [交互线稿 v3](2026-12-06-ui-wireframe-v3.html) 的公共配置、行情比较、筹码分布、基准曲线与导出：

| 功能 | 状态 | 说明 |
| --- | --- | --- |
| 候选池搜索 / 市场 / 类别 / 品种 / 数据口径 / 发行人联想 | 保留 | 后端分页 50 条 + 固定行高虚拟窗口不变。 |
| 排序（成交面额/天数/换手率/到期日/代码）与排序区间 | 保留 | 未改动。 |
| 期限观察日、最短/最长年限、应用/清除期限 | 保留 | 未改动。 |
| 左栏全选本页 / 清空勾选 | 保留并补强 | 新增本页已勾选计数；全选覆盖整页（含未渲染行）。 |
| 右栏全选本栏 / 清空勾选 | **恢复** | 线稿有、集成版缺失；本次补齐，并明确「清空勾选保留成员」。 |
| 移入 / 移出、导出已选、文件导入、粘贴导入、重名确认 | 保留 | 未改动。 |
| 分析篮成员勾选（参与行情比较） | 保留 | `PublicConfig` 成员区未改动。 |
| 公共观察期、恢复初始对照 | 保留 | 由 `ObservationRange` 承担。 |
| 行情比较：指标/基准/图形模式/插值/缺口/导出 SVG/导出 CSV/逐笔明细/来源 | 保留 | 未改动逻辑；逐笔明细表格改用共享固定表头壳。 |
| 同日比较、利差计算明细 | 保留 | 未改动。 |
| 筹码分布：单券/分组、手动档宽、窗口滑块、券日明细、逐笔 | 保留 | 未改动。 |
| 数据包导出范围（勾选券/当前页/全部券）与包含公共表 | 保留 | 未改动；空勾选仍禁用。 |
| 数据包导入预检、68 冲突清单、确认写入 | 保留 | 冲突清单增加冻结列与滚动区，语义不变。 |
| 数据集浏览器 9 表分离 | **调整** | 按方案 A 改为 6 张单券工作表 + 3 张公共参考表，取消点券码直接打开。 |
| 删除整券 / 日期区间删除 | 保留并补强 | 改为作用于待选名单；区间删除要求日期草稿与已应用一致，否则禁用并提示。 |

有意变化（非遗漏）：目录与工作簿的打开路径由两条合为一条；日期改为显式「应用日期」；市场不适用改为说明而非空表。

## 4. 自动化测试、构建与回归

| 项目 | 命令 | 结果 |
| --- | --- | --- |
| 前端单测 | `cd site/app && npm test` | 97 项，全部通过（含双构建产物隔离扫描） |
| 本地构建 | `cd site/app && npm run build:local` | 通过，产出 `dist-local`（含 `controls-reference.html`） |
| 云端构建 | `cd site/app && npm run build:cloud` | 通过，仅 `index.cloud.html`，无本地内容 |
| 前端 E2E | `cd site/app && npx playwright test --config=playwright.config.mjs` | 21 条全部通过 |
| 压测 E2E | `cd site/app && npx playwright test --config=playwright.stress.config.mjs` | 2 条全部通过（50k 目录，含目录整页全选与跨页元数据） |
| 后端测试 | `.venv/bin/python -m pytest tests -q --ignore=tests/test_site.py` | 107 通过、3 跳过 |
| 原生窗口 | `cargo tauri dev` + 隔离 `BOND_OBS_DATA_DIR` | 启动成功，IPC 正常，`/api/observatory/meta` 返回 200 |

以上由独立回归代理在源码指纹一致（`887b14…`）的两次独占运行中复现，两次结论一致：97/97、21/21、2/2、107 passed。压测证据（两次一致）：

```text
DATASET_STRESS_EVIDENCE={"total":50000,"rendered":50,"firstPageChecked":50,"applied":100,"active":"012680492.IB","tag":"26华发集团SCP002012680492.IB"}
```

说明：`tests/test_site.py` 依赖被 gitignore 的 `data/base/manifest.json`（旧发布流水线），在本次改动前的基线上同样失败，属环境缺失，与本次 UI 改动无关。

所有测试只使用黄金样本与 `.tmp/` 下的隔离数据库（`BOND_OBS_DATA_DIR=.tmp/e2e-data`），未读写真实用户数据目录。

## 5. 截图

目录：`docs/superpowers/acceptance-screenshots/`

| 文件 | 内容 |
| --- | --- |
| `01-dashboard-claude-paper.png` / `02-dashboard-codex-crisp.png` | 分析看板双主题 |
| `11-workbook-basic-claude-paper.png` | 单券工作簿基本要素 |
| `12-workbook-valuation-claude-paper.png` / `13-workbook-valuation-codex-crisp.png` | 每日估值双主题 |
| `14-workbook-trades-scrolled-codex-crisp.png` | 逐笔成交横向+纵向滚动后固定表头/冻结列 |
| `15-public-config-select-all-codex-crisp.png` / `16-public-config-select-all-claude-paper.png` | 公共配置右栏全选双主题 |
| `17-controls-claude-paper.png` / `18-controls-codex-crisp.png` | 控件参照页双主题 |
| `19-public-benchmark-curves.png` | 公共参考表 |
| `20-package-conflicts-frozen.png` | 冲突清单冻结列 |
| `21-tauri-native-dashboard.png` / `22-tauri-native-workbook-trades.png` | Tauri 原生窗口 |

重新生成：`cd site/app && npx playwright test --config=playwright.screenshots.config.mjs`

## 6. 人工复核步骤

```bash
# 1) 准备隔离环境（不要用真实数据目录）
cd /Users/jarvis/Documents/Github/bond-obsevatory
.venv/bin/python -m pip install -r requirements.txt
npm --prefix site/app install

# 2) 启动原生桌面应用（隔离数据库 + 自动打开窗口）
BOND_OBS_DATA_DIR="$PWD/.tmp/manual-data" cargo tauri dev

# 3) 或只跑网页联调（另起隔离后端）
BOND_OBS_DATA_DIR="$PWD/.tmp/manual-data" BOND_OBS_PORT=18938 \
  BOND_OBS_TOKEN='manual-review-token-0123456789abcdef' \
  .venv/bin/python tests/e2e/start_backend.py
VITE_BOND_OBS_BASE_URL=http://127.0.0.1:18938 \
  VITE_BOND_OBS_TOKEN='manual-review-token-0123456789abcdef' \
  npm --prefix site/app run dev -- --host 127.0.0.1 --port 5173
```

操作清单：

1. **数据集浏览器**：勾选 `232680045.IB` 与 `102682614.IB`，确认此时下方工作簿仍为空态；点「应用选择」，工作簿应打开第一只券的基本要素。
2. 切到「每日估值」，改日期并「应用日期」；再点第二只券标签，表名与日期保持不变。
3. 切到「逐笔成交」，横向与纵向滚动：表头与成交日列应固定，分页器始终可见。
4. 切到「Wind 银行间日量价」查看 1 月 4～6 日 `NO_TRADE（已查无成交）` 与三个 `—`；切到交易所债券时该表应显示「市场不适用」。
5. 点「清空勾选」后「应用选择」：工作簿应回到空态，不得出现全库数据。
6. **公共配置**：右栏点「全选本栏」，计数应等于已加入数量；点「清空勾选」后成员数量不变；再全选并「← 移出」，成员才变化。
7. **双主题**：在左上/侧栏切换「暖陶纸质 / Codex 亮白」，确认选券、日期、当前表、页码都保留，图表与表格同步换色。
8. **控件参照页**：开发服务器下打开 `http://127.0.0.1:5173/controls-reference.html`，切换双主题检查各控件状态。
9. **写后刷新**：删除一只券后侧栏「本地库 N 券」应立即变化，无需切页。

## 6.1 独立审查后的修复（2026-12-13 第二轮）

第一轮实现经独立代码审查后，修复了 11 项 Important 问题。以下为实际修复内容，均已由自动化用例覆盖：

| 编号 | 问题 | 修复 |
| --- | --- | --- |
| I-01 | 跨页勾选的券在应用后丢失简称与市场，可能对不适用市场发出明细请求 | 勾选/全选时立即缓存成员元数据；市场未知时不再默认放行两个市场专属表，改为显式「市场未知」提示 |
| I-02 | 换券/换表/重新应用时先按旧页码或旧表多发一次请求 | 引入统一查询对象 `{code, sheet, page, start, end, revision}`，切券/切表/应用日期在同一事件内原子重置为第 1 页；事件处理函数取代分散 effect |
| I-03 | 未应用的日期草稿跨券、跨表残留 | 以 `appliedRange + appliedCodes + activeCode` 组成上下文键，任一变化都重置草稿与错误 |
| I-04 | 左栏「清空勾选」会清掉右栏与其他页的勾选 | 左右栏使用独立勾选状态；左栏清空只移除当前页 |
| I-05 | 公共参考表把市场筛选值当曲线编号发送（反向亦然） | 每张表独立保存 `{page, facet}`，只向对应接口发送对应字段 |
| I-06 | 看板逐笔冻结了错误的列（简称而非日期），其他时序表缺日期冻结 | 冻结改为按字段声明；工作簿所有时序表冻结 `trade_date`，公共表冻结各自识别字段；看板逐笔按 `日期` 冻结 |
| I-07 | 暖陶主题选中行的冻结列背景半透明，横向滚动时文字穿透 | 新增 `--row-selected-solid` 实色令牌，冻结单元格与选中/悬停态均为不透明；窄窗收缩目录冻结列宽 |
| I-08 | 导入后公共表不刷新、日期边界不重读 | `revision` 同时驱动工作簿、公共表与元数据重读；未被用户显式设置的窗口才跟随新边界 |
| I-09 | 目录换页/筛选期间仍可操作旧结果，末页删除后页码越界 | 目录响应按查询键匹配后才可用；加载期间禁用全选与行操作；删除导致页数减少时自动回落到最后一页 |
| I-10 | 诊断脚本可执行任意 JS 并进入正式构建 | 整个自截图与脚本入口 `cfg(all(target_os="macos", debug_assertions))`，正式包不含该能力 |
| I-11 | 部分验收断言恒真或只验证标题 | 改为独立预期：日期精确相等、迟到响应后比较行内容与页码、冻结列文本必须是日期、栏间勾选交叉断言、按原始行恢复数据库 |

另有回归代理发现的真实竞态一并修复：搜索防抖 effect 曾在挂载时无条件把页码重置为 1，会覆盖用户在防抖窗口内点击的「下一页」。

## 7. 尚未完成与后续事项

- 阶段二 DM/Wind 在线采集、进度通道与补数抽屉未开发（按任务范围）。
- 阶段三云端同步与管理员功能未开发。
- `tests/test_site.py` 依赖的旧发布数据（`data/base/`）不在仓库中，该文件保持既有失败状态，未在本次修改。
- Windows 与本机无 Python 净机未验证；原生窗口验证仅在 macOS 完成。
- `BOND_OBS_SNAPSHOT_SCRIPT` 仅在 macOS debug 构建中存在（`debug_assertions`），release 包不编译该代码路径。
- 控件参照页目前随本地构建产出，未加入桌面窗口导航；如需在应用内访问，应在阶段二统一路由时再决定。
