# Bond Observatory 界面精修与债券版 Wind 筹码图任务书

- **日期**：2026-12-18
- **适用分支**：`feat/phase2-macos-round9`
- **范围**：5 项前端交互/视觉优化与 1 项后端排序白名单扩展（不含股票换手衰减模型，100% 基于真实成交面额）

---

## 一、背景与目标

基于 Windows 实机桌面端走查反馈，本批任务集中解决以下 5 个问题：

1. **T1（数据导入表）**：修正普通债在 YTM 列下方错挂「源端暂无估值」的逻辑 Bug，并收紧「期限 / 剩余」列后的冗余留白。
2. **T2（数据集浏览器 → 债券目录）**：为目录表头增加跨分页全局升序 / 降序排序能力。
3. **T3（分析看板 → 行情比较）**：默认观察期改为最近 3 个月（替代全库跨度），同时保留「全区间」一键展开。
4. **T4（分析看板 → 同日比较）**：修复左侧 220px 控制栏中「参考券 A」下拉框被长券名撑破右边界的布局溢出。
5. **T5（分析看板 → 筹码分布 · 方案 B）**：升级为**债券版 Wind 筹码图**——规整整数/半整数价格坐标轴、同 Y 轴联动与 VWAP / 主峰 / 90% 集中区间边界参考线、筹码统计摘要卡、单券「筹码龄」新旧分层着色，以及分组对比的 SVG 水平堆叠峰图。

---

## 二、任务明细与技术方案

### 任务一（T1）：数据导入主体候选表格清理与估值状态修正

#### 1. 问题根因
- 在 `site/app/src/pages/ImportPage.jsx`（L379）中，代码使用 `yteState === 'source_null' || ytmState === 'source_null'` 生成 `valNote`，并渲染在 **YTM 单元格**下方。普通不含权债天然没有行权收益率（YTE 为空），却导致有明确 YTM 数值（如 `5.6597%`）的单元格下面也挂出「源端暂无估值」。
- `发行期限/原始剩余期限` 表头偏长，在宽屏表格自动分配列宽下视觉留白较多。

#### 2. 改动范围
- `site/app/src/pages/ImportPage.jsx`（主体候选表格渲染块，L368–L394）
- `site/app/src/pages/import/import.css`

#### 3. 具体设计
1. **独立判定 YTE 与 YTM 显示**：
   - 移除挂在 YTM 下的跨列副行 `valNote`。
   - **中债行权（YTE）列**：
     - 有数值时按 `fmtPct(bond.source_yte_pct)` 显示；
     - 若 `!bond.callable_flag` 且无 YTE 数值，显示 `—`（`title="普通债无行权收益率"`）；
     - 若 `bond.callable_flag` 且缺失 YTE，显示 `vLabel(yteState)`（如「源端暂无估值」）。
   - **中债到期（YTM）列**：
     - 仅根据 `ytmState` 与 `bond.source_ytm_pct` 独立显示数值或 `vLabel(ytmState)`。
2. **列头与列宽收紧**：
   - 表头 `发行期限/原始剩余期限` 精简为 `期限 / 剩余`；
   - 对代码、市场、发行规模、期限/剩余等短列补充紧凑列宽与 `white-space: nowrap`，消除右侧大段空白。

#### 4. 验收标准
- 普通不含权债（`callable_flag` 为假）且 YTM 有值时，YTE 列显示 `—`，YTM 列只显示百分比数值，不再出现错位的「源端暂无估值」。
- 含权债缺 YTE 或任意券缺 YTM 时，仅在对应缺失列准确标示状态。

---

### 任务二（T2）：数据集浏览器 → 债券目录表头升序 / 降序

#### 1. 问题根因
- `backend/app/services/observatory_query.py` 的 `query_basket()` 已内置 `sort_metric` 与 `sort_dir`，但 `backend/app/routers/dataset.py`（L53–L55）写死了 `code asc`，且 `DirectoryPanel.jsx` 表头为纯静态 `<th>`。

#### 2. 改动范围
- 后端：
  - `backend/app/services/observatory_query.py`：`SORTS` 字典补充 `"issuer": "b.issuer"`、`"market": "b.market"`。
  - `backend/app/routers/dataset.py`：`GET /api/dataset/bonds` 新增查询参数 `sort_by`（白名单：`code | name | issuer | market | days`，默认 `code`）与 `sort_dir`（`asc | desc`，默认 `asc`），非法值返回 `422` 或回落白名单校验。
- 前端：
  - `site/app/src/adapters/localApiAdapter.js`：`listDatasetBonds` 透传 `sort_by`、`sort_dir`。
  - `site/app/src/pages/DatasetBrowserPage.jsx`：维护 `sortBy`（默认 `'code'`）、`sortDir`（默认 `'asc'`）状态，切换排序时自动将 `page` 重置为 `1`。
  - `site/app/src/pages/dataset/DirectoryPanel.jsx` & `site/app/src/pages/dataset/dataset.css`：
    - 可排序列头（代码、简称、发行人、市场、成交天数）渲染为表头按钮，标注 `aria-sort="ascending" | "descending" | "none"` 与视觉指示符（`↑` / `↓` / `⇅`）。
    - 首次点击新列时：文本列默认升序（`asc`），数值列 `days` 默认降序（`desc`）；再次点击同一列则翻转方向。

#### 3. 验收标准
- 排序作用于全库结果（跨分页全局排序），而非仅当前页 50 条。
- 切换排序后自动回到第 1 页；`GET /api/dataset/bonds` 白名单外排序字段被安全拒绝。

---

### 任务三（T3）：分析看板 → 行情比较默认观察期改为最近 3 个月

#### 1. 问题根因
- `site/app/src/content/dashboard/DashboardContent.jsx`（L40–L44、L62–L67）在初始化 `shared` 与执行 `onReset` 时，直接把 `start` 设为 `bounds.first`、`end` 设为 `bounds.last`，导致全库跨度大时首屏默认拉取全区间。

#### 2. 改动范围
- `site/app/src/content/dashboard/DashboardContent.jsx`
- `site/app/src/pages/import/dateRange.js`（复用已有 `shiftChinaMonths` 工具函数）

#### 3. 具体设计
- 新增纯函数辅助 `defaultRecentThreeMonthsWindow(bounds)`：
  - 若 `bounds?.first` 与 `bounds?.last` 均存在：
    - `candidateStart = shiftChinaMonths(bounds.last, -3)`
    - `start = candidateStart > bounds.first ? candidateStart : bounds.first`
    - `end = bounds.last`
  - 否则回退 `{ start: bounds?.first || '', end: bounds?.last || '' }`。
- 在 `DashboardContent.jsx` 初次加载 `meta` 建立 `shared` 及 `onReset` 重置时使用该窗口。
- 「全区间」按钮、`ObservationRange` 输入框与 `workspaceState.js` 既有契约保持不变，用户仍可一键切回全区间。

#### 4. 验收标准
- 打开「分析看板 → 行情比较」，开始日期默认为 `max(bounds.first, bounds.last - 3个月)`，结束日期为 `bounds.last`。
- 点击「全区间」仍能展开到 `bounds.first ~ bounds.last`。

---

### 任务四（T4）：分析看板 → 同日比较控制栏下拉框溢出修复

#### 1. 问题根因
- `site/app/src/content/shared/observatory/observatory.css`（L4）中 `.bo-chart-grid` 左侧列宽限制为 `minmax(0, 220px)`，`.bo-settings` 内未对 `<select>` 与 `<label>` 设置 `max-width: 100%` / `min-width: 0`，导致较长的债券名称撑宽 `<select>` 并越过右分隔线。

#### 2. 改动范围
- `site/app/src/content/shared/observatory/observatory.css`

#### 3. 具体设计
- 为 `.bo-settings`、`.bo-compare-settings` 内的表单控件增加约束：
  - `.bo-settings label { width: 100%; max-width: 100%; min-width: 0; }`
  - `.bo-settings select, .bo-settings input[type="text"] { width: 100%; max-width: 100%; min-width: 0; box-sizing: border-box; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }`
  - `.bo-compare-controls fieldset { min-width: 0; max-width: 100%; box-sizing: border-box; }`

#### 4. 验收标准
- 在桌面默认窗口（1440px）与窄屏（≤ 900px）下，「参考券 A」与「高级双序列比较」下拉框严格收敛在左侧控制栏内，右侧对照表不受遮挡。

---

### 任务五（T5）：筹码分布重设计（方案 B：债券版 Wind 筹码图）

#### 1. 设计原则
- **100% 忠实于真实成交面额**：借鉴 Wind 筹码图的可视化与统计语言，但不引入股票换手衰减模型，避免信用债跨市场/缺精确存量时失真。
- **模型与视图分离**：所有分档、坐标轴、统计摘要与筹码龄计算放在纯函数模块 `chipsModel.js`，便于单元测试；`ChipsPanel.jsx` 专注 SVG 与交互渲染。

#### 2. 改动范围
- `site/app/src/content/shared/observatory/chipsModel.js`
- `site/app/src/content/shared/observatory/ChipsPanel.jsx`
- `site/app/src/content/shared/observatory/observatory.css`
- 单测文件：`site/app/tests/chips-wind-model.test.mjs`

#### 3. 核心模块设计

##### 3.1 规整步长与对齐坐标轴（`chooseNiceBinWidth` & `buildNicePriceAxis`）
- **规整步长阶梯**：`NICE_STEPS = [0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10]`。
  - 根据可见成交价跨度 `span = maxPrice - minPrice`（若 `span === 0` 则默认 `0.5`），从 `NICE_STEPS` 中选取使档数 `ceil(span / step)` 最接近目标区间 `[10, 22]` 的规整步长；
  - 若用户输入了合法的「手动档宽」，以手动档宽优先。
- **坐标轴对齐与刻度标签**：
  - 下界 `axisMin = floor(minPrice / step) * step`，上界 `axisMax = ceil(maxPrice / step) * step`（若单价则上下各留半个步长）；
  - 刻度值按步长精度格式化：`step >= 1` 显示 1 位小数或整数（如 `100.0` / `99.5`），`step >= 0.1` 显示 1–2 位小数，`step < 0.1` 显示 2 位小数，彻底淘汰 `100.1062 – 101.8624` 四位小数标签。
  - 分档函数 `chipBins(rows, width)` 对齐到规整网格（消除浮点误差如 `99.50000000000001`）。

##### 3.2 筹码统计摘要引擎（`computeChipStats(rows, bins, referencePrice)`）
输出供摘要卡与参考线使用的确定性指标：
- `totalFaceWan`：总成交面额（万元）
- `vwap`：成交量加权平均净价 `sum(price * face) / sum(face)`
- `peakPrice` / `peakBin`：筹码主峰所在价格档（成交面额最大档的中点、区间 `[low, high]` 及占比）
- `range90`：90% 筹码集中区间 `[p05, p95]`（按价格从低到高累计成交面额，分别在 5% 与 95% 累计面额处线性插值或取对应价格）及集中度 `(p95 - p05) / (p95 + p05)`
- `profitSharePct`：当前参考价（窗口内最新一日有效成交均价，无成交则退回最新估值净价）下方筹码占比 `sum(face where price <= refPrice) / totalFaceWan * 100`；无参考价时返回 `null`，界面诚实显示 `—`。

##### 3.3 单券「筹码龄」新旧分层（`bucketChipAge(rows, anchorEnd)`）
- 单券模式提供着色开关：`标准` / `筹码龄（新旧分层）`：
  - `short`（短线）：距 `anchorEnd` 自然日 `≤ 5` 天；
  - `medium`（中线）：`6 ~ 20` 天；
  - `long`（长线）：`> 20` 天；
  - 右侧筹码柱按 `long -> medium -> short` 水平堆叠着色，并展示图例与三层占比（%）。

##### 3.4 SVG 联动图与分组对比升级
- **单券视图**：
  - 左图（日成交均价走势 + 底部日成交面额柱）与右图（水平筹码峰）严格共享同一规整 Y 轴；
  - 叠加 3 类水平参考线（可悬浮/图例说明）：
    - **VWAP 加权成本线**（实线/点划线 + 右侧价格标签）；
    - **筹码主峰**（高亮标签）；
    - **90% 集中区间上/下边界**（虚线）。
  - 视角切换开关：**完整区间（默认）** vs **聚焦 95% 主区间**（当极端离群低价拉宽纵轴时，一键聚焦主筹码带；默认展示完整区间，不静默隐藏异常成交）。
- **分组比较视图**：
  - 将原来由数十行 `div` 拼出的四位小数区间列表，替换为**共享同一规整价格 Y 轴的 SVG 水平堆叠峰图**（各组独立面额 X 刻度，同档按所选债券分色堆叠）；
  - 左侧仅保留规整 Y 轴刻度（如 `100.0 / 99.5 / 99.0`），悬停任意价格档显示精确区间与各券面额明细；
  - 每组卡片顶部附一行简洁统计摘要（总面额 · VWAP · 主峰 · 90% 区间）。

#### 4. 验收标准
- 单券与分组模式均不再出现四位小数价格区间文字，纵轴显示规整数字刻度（如 `99.0 / 99.5 / 100.0`）。
- 筹码统计摘要（VWAP、主峰、90% 区间、参考价下方占比）与手动计算结果一致，单测覆盖边界情况（单日成交、零跨度、极端离群值、无参考价）。
- 筹码龄分层三层占比之和为 100%。

---

## 三、实施顺序与验证清单

### 1. 推荐实施顺序
1. **Batch 1（快速修复）**：T1（ImportPage 估值提示与列宽）→ T3（Dashboard 默认近 3 个月）→ T4（同日比较下拉框溢出）。
2. **Batch 2（前后端联调）**：T2（`observatory_query.py` + `dataset.py` 排序接口 + `DirectoryPanel` 表头排序）。
3. **Batch 3（核心重设计）**：T5（`chipsModel.js` 纯模型与单测 → `ChipsPanel.jsx` SVG 联动图、参考线、统计卡与分组峰图）。

### 2. 自动化验证命令
- **后端单测**：
  - `.\.venv\Scripts\python.exe -m pytest tests/backend/test_windows_compat.py tests/backend/test_dataset_sort.py -v`（新增覆盖 `/api/dataset/bonds` 排序白名单与跨页排序）
- **前端单测与构建**：
  - `node --test site/app/tests/round8-dates.test.mjs site/app/tests/chips-wind-model.test.mjs`
  - `npm --prefix site/app run build:local`
- **桌面打包同步**：
  - `pnpm sidecar:build`（T2 修改了 `backend/`，必须重打 Windows Sidecar）
  - `pnpm tauri:dev` 实机走查图 1～图 5 对应页面，确认无溢出、排序正确、筹码图坐标轴与参考线清晰准确。
