# 阶段一收官修订交付说明（2026-12-14）

本轮针对独立 Review 实测发现的问题做定点修复。保留全部既有成果，未提交、未推送。

## 1. 逐项修复结果

### P0-01 「全部筛选结果」被 200 条分页上限截断（已修复）

**复现**：`.tmp/stress_50k.sqlite`

```text
no filter total=50000 items=200
IB       total=16674 items=200
```

**根因**：`export_scope` 调用分页查询并传 `page_size=50000`，而 `query_basket` 内 `page_size = min(200, …)`，所以券码只到前 200 个。

**修复**：
- 新增 `query_basket_codes()`：复用同一套 `_filters`，只 `SELECT bond_code`，不跑流动性聚合与行权证据；无 200 上限，可选 `limit` 并返回 `truncated` 标记。
- `export_scope` 改用它，同时返回 `filtered_codes / filtered_total / filtered_truncated / library_total / library_truncated / export_limit`。
- 上限 `EXPORT_SCOPE_LIMIT = 50000`：**超限时明确返回 truncated，抽屉拒绝导出并提示缩小范围**，不再静默截断。
- 抽屉关闭时清空范围并作废在途请求，重新筛选后不会复用旧名单。

**真实文件验证**（`phase1-stress` 内，同时校验 API 与下载文件）：

```text
SCOPE_50K_EVIDENCE={"library":50000,"apiCodes":50000,"fileRows":50000}
```

即：筛选总数 = 接口返回券码数 = 导出文件唯一券码数 = 50,000。IB 筛选（16,674）同样在接口层验证完整。

### P0-02 设置页抽屉持续请求（已修复）

**根因**：`PackageTransferDrawer` 的 `filterQuery={}` 默认值每次渲染都是新对象，被 `useEffect` 当作筛选变化。

**修复**：依赖改为序列化后的 `filterKey`；`!open` 时重置 scopes 并递增请求序号。

**实测**：

| 状态 | 修复前 | 修复后 |
|---|---:|---:|
| 打开抽屉 | 持续请求 | 1 次 |
| 静置 3 秒新增 | 约 119 次 / 4 秒 | **0 次** |

自动化：`phase1-final-hardening`「settings drawer is idle: no repeated export-scope requests」断言打开后 4 秒内新增请求为 0。

### P0-03 「全区间」跨券日期污染（已修复）

**根因**：`resetDates()` 异步取 `table-bounds` 后直接写日期，未校验当前券/表/版本。

**修复**：
- 请求序号 `boundsRequest` + 上下文快照（`code`、`table`、`revision`）双重校验，旧响应直接丢弃。
- 切券时递增序号，作废在途请求。
- 取边界失败时保留原有效范围并提示，不再静默扩大。

自动化：`phase1-final-hardening`「full-range bounds response for the previous bond never changes the current bond」——延迟 A 请求、切到 B、释放 A 后，B 的已应用日期仍为原值且不含 A 的 `2026-01-04`。

### P0-04 macOS 应用包签名（已修复）

**复现**：`codesign --verify --deep --strict` → `code has no resources but signature indicates they must be present`（`flags=linker-signed`，`Sealed Resources=none`）。

**修复**：新增 `scripts/sign_macos_bundle.sh`
- 只对外层 .app 做 ad-hoc 重签，**不使用 `--deep`**；
- 内嵌 PyInstaller sidecar 用 `--preserve-metadata` 保留其原有身份。

> 期间的坑：`--deep` 会把 sidecar 重签成 bundle identifier 并加 hardened-runtime 标志，导致 PyInstaller 启动时解出的 `libpython3.12.dylib` 因 Team ID 不一致被 dyld 拒绝（`different Team IDs`）。因此必须以"外层签名 + 嵌套保持原样"的方式处理。

**验证结果**：

| 检查 | 结果 |
|---|---|
| `.app` `codesign --verify --strict` | ✅ valid on disk / satisfies its Designated Requirement |
| DMG 内 `.app` 同上 | ✅ 通过 |
| DMG 内 sidecar 签名 | ✅ 通过 |
| sidecar 独立启动 | ✅ `/api/health` 200，日志 0 错误 |
| 三次启动 / 退出 | ✅ 已复验，见下 |

DMG 已用签名后的 .app 重新打包，sha256 `a4c217e77788ecd2fb0d4a72…`。

**仍未做**：无 Apple Developer ID 证书、无公证。这不影响本机与结构完整性，但跨机首次打开仍可能有 Gatekeeper 提示。

### 边界问题（同轮修复）

| # | 问题 | 处理 |
|---|---|---|
| 5 | 同券同时有精确与近似存量时被标为「精确」 | 新增 `mixed` 状态：`balancePrecision="mixed"`，标签「部分精确（Wind 精确 N 日 · DM 近似 M 日）」；筛选用 `EXISTS(is_approx=1)` 与标签一致 |
| 6 | 筹码紧凑日期/编辑中空值拖动滑块异常 | 新增 `parseDraft()`（支持 YYYY-MM-DD 与 YYYYMMDD，非法/空返回 null）与 `sliderValue()` 安全取值；两端滑块的变更都经过解析 |
| 7 | 移除当前券时先发新券旧表旧页请求 | 用渲染期派生的 `effectiveSheet/effectivePage` 替代事后 effect：同一次渲染即确定新券的基本要素与第 1 页 |
| 8 | 搜索防抖 250ms 内仍可操作旧结果 | 新增 `pendingSearch`，文本与已生效搜索不一致期间 `resultFresh=false`，全选/勾选/移入全部禁用 |
| 9 | 公共参考表日期草稿/边界未按表独立 | `blankState()` 为每张表保存 `{page, facet, draft, dates}`；切表保留各自的草稿与已应用日期；`setFacet` 补上展开旧状态（原实现会丢 draft/dates 导致崩溃） |
| 10 | 目录宽窗未冻结简称、窄窗宽度覆盖失效 | 目录改用 `freeze-w-*` 多列冻结（勾选 + 代码 + 简称），窄窗规则改为覆盖同组自定义属性；删除失效的 `freeze-check` 规则 |
| 11 | `phase1-export-scope` 测试竞态（读到 NaN） | 改为 `expect.poll` 等待本地全库数量出现真实数字，不弱化断言；50k 导出用例改为从页面捕获真实后端 origin，避免随机端口失败 |

## 2. 测试结果

| 项目 | 结果 |
|---|---|
| 前端单测 | 97 passed / 0 failed |
| 主 E2E | 35 passed |
| 压测 E2E | 6 passed |
| 后端 pytest（排除旧 `test_site.py`） | 107 passed / 3 skipped |
| 双构建 + 产物隔离 | PASS |
| Rust 测试 | PASS |
| 正式包三次启停 | PASS |
| **一期总检（未用 `--skip-desktop`）** | **PASS，12 项全 PASS，无 SKIP** |

三次启停明细（`.tmp/acceptance-logs/12-packaged-desktop-three-restart-smoke.log`）：每次 `exit_code 0`、`health_status ok`、`bond_count 24`、`remaining_sidecars 0`；健康握手 1.4–3.9 s，退出 0.10–0.47 s。

`tests/test_site.py` 仍因 `data/base/manifest.json`（被 gitignore 的旧发布数据）失败，属既有环境缺失。

## 3. 交付物

| 产物 | 路径 |
|---|---|
| .app | `/Users/jarvis/Documents/Github/bond-obsevatory/src-tauri/target/release/bundle/macos/Bond Observatory.app`（23.65 MiB） |
| DMG | `/Users/jarvis/Documents/Github/bond-obsevatory/src-tauri/target/release/bundle/dmg/Bond Observatory_2.0.0_aarch64.dmg`（19.51 MiB，sha256 `a4c217e77788ecd2fb0d4a72…`） |
| 总检报告 | `.tmp/phase1-acceptance-report.json` |
| 日志 | `.tmp/acceptance-logs/` |
| 导出对账 | `.tmp/export-reconcile/`、`.tmp/export-50k-all.sqlite` |

## 4. 人工复核

```bash
cd /Users/jarvis/Documents/Github/bond-obsevatory

# 签名（每次重建后执行一次）
codesign --verify --strict --verbose=2 "src-tauri/target/release/bundle/macos/Bond Observatory.app"

# 完整总检（不要加 --skip-desktop）
.venv/bin/python scripts/verify_phase1_acceptance.py \
  --app "$PWD/src-tauri/target/release/bundle/macos/Bond Observatory.app"

# 关键回归
cd site/app && npm test
npx playwright test --config=playwright.config.mjs
npx playwright test --config=playwright.stress.config.mjs
```

手工核对：

1. 设置 → 打开数据包抽屉 → 静置 10 秒：网络面板应只有 1 次 `/api/dataset/export-scope`。
2. 五万券库搜索任意条件后打开抽屉：显示「全部筛选结果（真实总数）」，与导出文件券数一致；超过 50,000 时按钮禁用并给出说明。
3. 应用 A、B 两券 → A 的 Wind 表点「全区间」→ 立刻切到 B：B 的已应用日期不变。
4. 制作一只同时含精确与近似存量的券：目录应显示「部分精确（… 日 · … 日）」。

## 5. 未完成 / 未验证

- **Windows 与无 Python 净机**：未验证，不宣称通过。
- **Apple 公证**：未做（无开发者证书）；本机与结构完整性已通过，跨机分发仍可能有 Gatekeeper 提示。
- 阶段二采集、阶段三云端未开发（按范围）。
- `tests/test_site.py` 依赖的旧发布数据不在仓库，保持既有失败状态。
