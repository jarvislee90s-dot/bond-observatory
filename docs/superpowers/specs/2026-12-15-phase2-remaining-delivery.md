# 阶段二第二轮交付：从离线原型到可验收的采集闭环（2026-12-15）

依据 [`plan-phase2-data-ingestion.md`](../plans/plan-phase2-data-ingestion.md) §0 A～F 批次（2026-12-15 修订版）。上一轮交付见 [`2026-12-14-phase2-delivery.md`](2026-12-14-phase2-delivery.md)。

**范围声明**　本轮把「离线假源跑通」推进到「真实 DM 采集已实机验证 + 后台执行 + Wind macOS 实机驱动 + 模板与官网曲线」。**macOS 真实 Wind 取数已于 2026-12-15 实机验证（§5）**；Windows COM 未实机验证，无 Python 净机与 Apple 公证仍未验证。

---

## 1. 本轮修复的既有缺陷（均有回归测试）

| # | 缺陷 | 根因 | 修复 | 证据 |
|---|---|---|---|---|
| 1 | 「清除凭证」实际返回 HTTP 400 `Disallowed CORS method` | `main.py` 的 `allow_methods` 缺 `DELETE` | 加入 `DELETE`，并把预检写成测试 | `test_delete_preflight_is_allowed_for_credential_clear` |
| 2 | **任何配置了系统 HTTP 代理的机器都无法无头登录 DM** | `urllib` 读取 macOS 系统代理，把 `http://127.0.0.1:<port>` 也发给代理，CDP 端点永远「未就绪」 | 回环请求改用 `ProxyHandler({})` 裸 opener | 实机：修复前 `BROWSER_UNAVAILABLE`，修复后登录成功（§3） |
| 3 | 凭证是自研 XOR 流，无完整性校验 | 原型实现 | 改 AES-GCM + 独立 32 字节密钥（0600），密文被篡改会**认证失败**而不是解出乱码；旧格式明确拒绝并要求重录 | `test_credential_file_is_authenticated_and_permission_is_enforced`、`test_legacy_xor_file_is_refused_*` |
| 4 | 「测试连接」只要拿到 Cookie 就报成功，真实业务查询其实全部失败 | 会话契约错误：DM 每次 REST 调用都用 `device_id`/`v`/`qIntl` 签名 | 会话必须含签名元数据；测试连接改为**真实业务读取**（签名搜索 + 估值页） | `test_business_probe_reads_real_endpoints`；实机 `valuation_rows: 28` |
| 5 | DRAFT 方案在 active 里查不到，关窗即丢失且仍占锁 | `active_plan` 只查三个运行态 | `active` 包含 DRAFT；创建改 `BEGIN IMMEDIATE` 内查重；横幅提供「继续/删除草稿」 | `test_draft_is_recoverable_and_blocks_a_second_plan`、`test_two_connections_cannot_both_create_a_draft`、E2E 重载场景 |
| 6 | 已 COMPLETED 的方案还能被暂停/放弃 | 状态机缺终态保护 | 终态拒绝 pause/abandon/retry | `test_terminal_plan_cannot_be_paused_or_abandoned` |
| 7 | 强退后方案永远停在 RUNNING，锁不释放 | 无启动恢复 | `recover_interrupted()` 在 `create_app` 里执行一次 | `test_restart_recovery_parks_running_plans_and_requeues_items` |
| 8 | 「暂停」会丢掉正在采的那只券 | 提交时要求方案仍是 RUNNING | 规则改为「暂停在券边界生效」：已 RUNNING 的券可提交；放弃/终态仍绝对禁止迟到写入 | `test_pause_at_bond_boundary_keeps_committed_bonds` |
| 9 | Wind 驱动是桩：脚本只把数据写进工作表，读回永远是空 | 原型实现 | 重写为真 AppleScript（`formula` 属性、稳定值轮询）+ Windows COM `DispatchEx` | 实机 Wind 取数（§5）；`test_mac_driver_splits_45_days_into_three_batches` |
| 10 | 非默认卷安装的 Excel 被判为「未安装」 | 只查 `/Applications` | 增加 `/Volumes/Macintosh HD/...` 与 LaunchServices 解析 | 实机：检测到 `/Volumes/Macintosh HD/Applications/Microsoft Excel.app` 16.110.3 |
| 11 | 导入页截图暴露两处 UI 缺陷：终态日志重复、COMPLETED 后横幅仍显示「未完成」 | 轮询回调按方案 ID 去重但未按状态去重；横幅未在终态清空 | 回调 key 改为 `plan_id:status`；终态立即清空横幅并重读 active | 截图 33 复核（修复前后对比） |
| 12 | 两条二期 E2E 在验收跑（随机端口）失败，在开发者默认端口通过 | 测试里硬编码 `127.0.0.1:18938`，且 dev-server 代理固定指向 8765 | 适配器把解析后的 `baseUrl/token` 发布到 `window.__BOND_OBS_BACKEND__`，E2E 用它发请求；不再硬编码端口 | `phase2-wind-template` / `phase2-import-wizard` 在默认与随机端口均通过 |

---

## 2. 新增能力（批次 A～E）

### A · 方案可恢复、设置可用
- 凭证：AES-GCM 认证加密，权限失败**中止保存**而不是静默放行；密钥在凭证与会话都清空后删除。
- 会话：`cookies` + `device_id`/`v`/`qIntl`/`brokerPermissionSet`；Cookie-only 会话被拒绝。
- 人工验证窗口生命周期：`POST/GET/DELETE /api/settings/dm/auth-browser` + `POST .../complete`，完成后**再次用业务读取验收**，超时自动回收。

### B · 真实 DM 搜索与空库首采
- `POST /api/import/search/issuers`、`/search/bonds`：真实搜索结果（`onshoreBondWithScore` / `comInfoWithScore`），`<em>` 高亮剥离、转债/ABS/境外债归入 `unrecognized`、同名多码进 `ambiguous`。
- 粘贴解析按换行/空格/中英文逗号切分，返回 `matched / ambiguous / unrecognized`。
- **选择令牌**：确认后的新券由服务端 HMAC 签名（绑定进程、15 分钟），预估/创建接受该令牌；未验证的新券明确拒绝（`UNVERIFIED_NEW_BONDS`）。
- 新券身份随方案项目持久化；**首次采集在主档与业务数据同一事务内写入**，失败不留空壳券。
- 边界说明：DM 搜索接口没有分页游标，发行人券列表是**有界首页**，`truncated=true` 时界面提示，不宣称完整。

### C · 缺口执行与后台任务
- `ImportRunner`：每个应用实例一个后台执行者；`/start`（及兼容 `/execute`）只派发一次，重复调用返回 `ALREADY_RUNNING`。
- 每券执行前**重算真实缺口**并只请求缺口区间（连续日期合并为窗口），已完成日期不再请求。
- 每券单事务；`EMPTY_BATCH_FOR_GAP` 记为失败而不是 DONE。
- `DM_ONLY` 不构造 Wind；CAPTCHA 暂停为 `PAUSED_CAPTCHA`；单券失败不阻塞后续券；批末有失败保持 `PAUSED_USER` 持锁。
- 前端 `useImportPlan` 每秒按 ID 轮询，只保留一个在途请求，终态停止；切页不中断。

### D · Wind 真实驱动
- `wind_base`：`cell_state()`（number/blank/pending/invalid）、`b_dq_amount` 元→万元**只除一次**、`NO_TRADE` 三列全 NULL、余额 ×10000 归一化。
- `wind_mac`：AppleScript，20 行/批、`b_*` 直调、稳定 3 秒轮询、代码与日期走 argv（不拼接脚本）、只关闭自建工作簿；`-1743` 给自动化授权指引，`-1712` 明确提示「Excel 有模态对话框待处理」。
- `wind_win`：`DispatchEx` 隔离实例、`CoInitialize`/`CoUninitialize` 配对、`WDF.Addin` 校验、正控、`Visible=False`、`finally` 退出；静态测试禁止 `.GetActiveObject(`。
- `Info.plist` 声明 `NSAppleEventsUsageDescription`，并接进 `tauri.conf.json` 的 `bundle.macOS.infoPlist`。

### E · 模板补数与中债曲线
- `wind_template_importer`：下载/预检/提交；**任一未收录券整包拦截**；NO_TRADE 三列必须为空；近似升级为精确；已精确/已 OK/NO_TRADE 不覆盖；令牌单次使用、15 分钟过期、按工作库绑定；预览后删券拒绝提交；拒绝公式单元格。
- `curve_sync`：仅公开 HTTP（无 Wind、无云端），31 天切窗、正控失败整次不写、与已发布节点冲突拒绝。
- 设置页新增「缺口模板补数」抽屉与「公共基础设施」卡（二期官网更新可用，三期云端同步禁用）。

---

## 3. 真实 DM 采集验证（本机、隔离库）

使用 `.env` 中已授权账号、**只读访问 DM**，写入**临时库副本**（真实用户库未触碰）。时间 2026-12-15。

| 步骤 | 结果 |
|---|---|
| 本地库是否已有 `2228006.IB` | **0 行**（确认是「新券」） |
| 无头登录 + 签名元数据 | `device_id/v/qIntl` 均取得；`brokerPermissionSet` 为空列表（该账号无经纪权限限制） |
| 真实业务读取（测试连接） | `ok: true`，搜索命中 1，**估值 28 行**（2026-11-25 ~ 2026-12-15） |
| 搜索解析 | `22中国银行二级01` → `2228006.IB` / 中国银行股份有限公司 |
| 缺口规划 | `FULL`，目标区间 2026-11-25 ~ 2026-12-05，DM 缺口 8 个交易日 |
| 采集结果 | 估值 **8**、逐笔 **87**、主档 **1**；交易所日聚合 0（该券为银行间） |
| 库内抽样 | 估值 2026-11-25 净价 100.281 / YTM 1.9224 / YTE 1.471；逐笔 2026-11-25 10:33:02 银行间 100.2845 / 1.475% |
| 主档身份 | `22中国银行二级01` / 中国银行 / IB；`extra_json` 含 `com_uni_code=10006784`、`bond_uni_code=1000395297`、评级 AAA |
| 重复采集 | 同区间再规划 = **SKIP，缺口 0** |
| 写入差异 | `bonds +1`、`dm_valuations +8`、`dm_trades +87`，其余表 0 |

**真实字段契约（本轮实测确认，已写进测试夹具）**

- 成交：`issueTimeDisplay`、`priceSourceDisplay`、`netPrice`、`yield`（带 `%`）、`volume`、`amount`（万元）、`remainingTenor`。
- **未成交报价的 `volume`/`amount` 是字符串 `"--"`**，必须落 NULL；写成 0 会伪造一笔零规模成交。本轮实测 87 笔中 79 笔为 `"--"`。
- 估值：`valuationDate`、`valuationType`（1=到期/2=行权）、`reliabilityType`（1=推荐）、`valuationNetPrice`、`valuationYield`、`remainingTenorYear`。
- 会话元数据只在 dashboard 内嵌的 quote-web 应用启动后才出现（`device_id` Cookie 与首个签名请求），登录函数需等待两者**同时**就绪。

---

## 4. 测试结果

| 项目 | 结果 |
|---|---|
| 后端 pytest（`tests/backend`） | **142 passed / 2 skipped** |
| 前端单测 | **97 passed** |
| 主 E2E（全部） | **47 passed**（默认端口）；随机端口下二期两套 **9 passed** |
| 双构建 | `build:local` / `build:cloud` 均成功 |
| 冻结 Sidecar | 23 MB，独立启动，`/api/health` 与 `/api/settings/wind?probe=true` 正常 |
| 实机 Wind | Excel 16.110.3 + Wind 加载项：静态字段、量价、金额换算、存量均与黄金库/探测报告一致（§5） |
| 正式包（含签名 DMG） | `.app` 29 MB，DMG 26 MB；`codesign --verify --deep --strict` 对构建目录与挂载镜像内 `.app` 均通过；内外主程序与 Sidecar 逐字节一致；`NSAppleEventsUsageDescription` 已进包 |
| 三次启停 | 全部 `exit 0` / `health ok` / 24 券 / 残留 sidecar 0 |
| 一期总检（未加 `--skip-desktop`，最终 `.app`） | **PASS，12/12，无 SKIP**（`.tmp/phase1-acceptance-report.json`） |
| 打包契约测试 | 4 passed（hook 模块清单、crypto 引入、Info.plist、生产路径禁用 playwright/selenium/keyring） |

DMG：`src-tauri/target/release/bundle/dmg/Bond Observatory_2.0.0_aarch64.dmg`，sha256 `4aa23bec85f19528f66ea628fe2362805d837db6f860c521bbc13cefa4e23211`（含 Wind 实机修复后的最终重建）。

本轮新增测试文件：
- `tests/backend/test_dm_source_contract.py`（13）：真实录制字段、`<em>` 剥离、转债/境外债分流、重名、粘贴解析、同秒去重、交易所聚合对账、`"--"`→NULL、业务探测、会话契约、AES-GCM 篡改检测、旧格式拒绝、空库首采、失败不留壳券、令牌签名/过期/篡改。
- `tests/backend/test_import_runner.py`（9）：连续区间合并、只请求缺口、暂停边界、CAPTCHA、单券失败后继续、重复派工拒绝、重启只跑剩余、空批次判失败、DM_ONLY 不建 Wind。
- `tests/backend/test_wind_drivers.py`（13）：pending/blank/invalid 三态、单位只除一次、NO_TRADE 通过 schema CHECK、20 行分批、45 天 3 批、COM 静态隔离、非默认卷 Excel 探测、近似升级。
- `tests/backend/test_wind_template.py`（14）：模板结构、未知券整包拦截、xlsx/csv 提交、近似升级、已应答不覆盖、令牌过期/跨库、非法行、冲突重复、公式拒绝、预览后删券、曲线切窗与正控拒绝。
- `tests/backend/test_phase2_bundle.py`（4）：打包契约。
- `tests/e2e/phase2-wind-template.spec.mjs`（3）：抽屉拦截/提交/真实落库、两种格式下载、曲线卡分层。

---

## 5. 真实 Wind 采集验证（本机 macOS，2026-12-15）

Excel 模态窗口处理完毕后，同一份 `probe_wind_live.py` 实机跑通；并另用 `probe_wind_into_db.py`
验证了「真实 Excel/Wind → NormalizedBatch → 单事务写库」的完整链路（隔离库副本）。

| 项 | 实机结果 |
|---|---|
| 驱动探测 | `mac_applescript`，`available: true`，Excel 16.110.3 @ `/Volumes/Macintosh HD/...`，Wind 加载项已安装 |
| 静态字段（免联网） | `232480007.IB` → `[15.0, '10+5', 10.0, '2039-02-05', '2024-02-05']`；`102682614.IB` → `[3.0, 0.0, 0.0, '2029-07-16', '2026-07-16']`，与 12-06 探测报告一致 |
| `b_dq_volume` | `232480007.IB / 2026-11-25` → **8160.0**；`232680045.IB / 2026-11-02` → **476000.0** |
| `b_dq_avgprice` | `232480007.IB / 2026-11-25` → **105.8018995098**；`232680045.IB / 2026-10-30` → **100.122** |
| `b_dq_amount`（元→万元） | `232680045.IB / 2026-10-30` → 3.3240504E+9 → **332405.04 万元**；`2026-11-02` → **475444.984 万元** |
| `b_info_outstandingbalance` | `149358.SZ` → **6.67661**；`232480007.IB` → **300.0** — 与黄金库 `outstanding_wan` 逐位相同 |
| 写库差异（隔离副本） | `wind_interbank_daily +2`（两条 OK）、`historical_outstanding +1` 且**近似行升级为精确**（999 → 300.0，`is_approx` 1→0，`source_label='Wind Excel'`） |
| 与黄金库比对 | `232480007.IB / 2026-10-30` avg 106.9026 / face 46000 / amount 49175.196 完全一致；`2026-11-25` avg 105.8018995 / face 8160 一致 |

### 本轮实机发现并修复的 4 个 Wind 驱动缺陷（均有测试）

1. **公式缺前导 `=`**：写进单元格后被当作文本，读回的是公式本身而非数值。已补 `=`。
2. **债券代码未加引号地嵌进公式**（`b_dq_volume(232480007.IB,A2,10000)`）——Excel 解析报错，单元格永远是错误文本，稳定轮询死等。改为引用 `$A$1` 单元格（代码写在 A1），同时消除注入面。
3. **加载态 `"Fetch..."` 被当成稳定值**：AppleScript 侧只用数值快照比较，`Fetch...` 停留 3 秒就会被接受。现在仅接受 `integer`/`real` 类型（AppleScript 的 `is number` 恒为 false，正确写法是 `(class of v) is in {integer, real}`，已实机验证）。
4. **存量余额被多乘 10000**：`workflow/normalize.py` 的旧口径是 ×10000，但本机加载项返回的 `b_info_outstandingbalance` **已经是万元**（149358.SZ=6.67661、232480007.IB=300.0，与黄金库一致）。已改为不缩放，并写进测试注释说明两套口径的差异。

另：Wind 对非活跃期/无面额成交返回 `0`，`normalize_ib_day` 将 0 归一为 `face_volume_wan=NULL`（不伪造零规模成交），同时保留 `OK` 状态与正的价格/金额。

---

## 5b. 仍未验证 / 环境受限（不得视为通过）

1. **Windows COM 未实机验证**：`wind_win.py` 只通过静态守卫与替身测试（无 `.GetActiveObject(`、`DispatchEx`、`CoInitialize`/`CoUninitialize` 配对、正控常量）。需在装有 Excel+Wind 的 Windows 上跑同一份探测脚本。
2. **真实中债官网完整同步未实机执行**：`curve_sync` 只用假 `post` 验证了切窗、正控拒绝与冲突拒绝；上一轮曾实机访问过 `queryTree`（HTTP 200），但完整 65 天同步未跑。可用 `POST /api/import/curves/sync` 在授权环境验证。
3. **DM 发行人券列表不完整**：搜索接口无分页游标，结果受 `pageSize` 上限约束，界面已标注 `truncated`；「列出某发行人全部存续债」仍是下一步能力。
4. **无 Python 净机、Apple 公证、Windows 打包**：未做。本机为 ad-hoc 签名。
5. **`brokerPermissionSet` 取值**：该账号实测为空列表且逐笔采集正常；若遇到有经纪权限限制的账号，需确认该字段是否影响可成交范围。
6. **Wind `b_dq_volume` 偶发 0**：`232680045.IB / 2026-10-30` 当天 Wind 返回 0（尽管 `b_dq_amount`、`b_dq_avgprice` 有值，探测报告当时记录为 332000）。按现行规则存 `face_volume_wan=NULL` 而不伪造；该差异属 Wind 源数据侧变化，建议向 Wind 确认。

---

## 6. 人工复核

```bash
cd /Users/jarvis/Documents/Github/bond-obsevatory

# 后端
.venv/bin/python -m pytest tests/backend -q

# 前端
npm --prefix site/app test
cd site/app && npx playwright test --config=playwright.config.mjs && cd ../..

# 真实 DM（隔离库，只读访问 DM）
.venv/bin/python .tmp/probe/probe_dm_real_import.py

# 真实 Wind（实机读取；如遇 Excel 模态对话框提示，先处理对话框）
.venv/bin/python .tmp/probe/probe_wind_live.py
.venv/bin/python .tmp/probe/probe_wind_into_db.py   # 真实 Wind 写入隔离库并核对近似升级

# 一期总检 + 正式包启停
.venv/bin/python scripts/verify_phase1_acceptance.py \
  --app "$PWD/src-tauri/target/release/bundle/macos/Bond Observatory.app"
```

手工核对要点：
1. 设置页保存 DM → 「测试连接（真实业务读取）」应显示券码、搜索条数与估值行数，而不是只说「登录成功」。
2. 导入页步骤一用「发行人搜索」查一个新券 → 勾选 → 加入名单 → 预估（FULL）→ 确认执行：横幅消失、状态轮询到 COMPLETED、日志只有三条（创建/派发/结束）。
3. 关掉窗口再打开：若之前只确认未执行，横幅应显示「已确认但尚未执行」并提供继续/删除草稿。
4. 设置页「缺口模板补数」：上传含 `999999.IB` 的 CSV 应整包拦截并列出代码；换成合法文件可提交，近似存量升级为精确。
5. Wind 卡「重新检测」应显示 Excel 路径（本机为 `/Volumes/Macintosh HD/...`）与加载项状态。

---

## 7. 第三轮修订（2026-12-16）· 数据正确性与任务可靠性

独立 Review 发现的单位、映射、状态机、Wind 驱动与中债同步问题已逐项修复；
**受保护黄金样本、真实用户数据库未修改**（黄金 SHA-256 仍为 `320a72d3…a77589`，用户库 mtime 仍为 12-13 14:09）。Windows COM、无 Python 净机与 Apple 公证仍单列为未验。

### 7.1 存量余额单位（Wind 亿元 → 万元）

独立发行人披露证据：

| 债券 | Wind `b_info_outstandingbalance` | 发行人披露 | 正确 `outstanding_wan` |
|---|---:|---:|---:|
| 149358.SZ（H1 万科 02） | 6.67661 | 667,661,000 元 = 66,766.1 万元 | 66,766.1 |
| 232480007.IB（24 建行二级 01B） | 300.0 | 300 亿元发行规模 = 3,000,000 万元 | 3,000,000 |

- `wind_base.convert_yi_to_wan` 在 Provider 边界 **×10000 一次**；`normalize_outstanding` 输出万元；模板/工作簿/换手率沿用万元。
- 黄金库原值（`Wind` 标签）是历史冻结数据，**未修改**；新采集只写换算后的万元。
- 旧工作库迁移工具：`scripts/migrate_balance_units.py <隔离副本>`（默认 dry-run，`--apply` 才写；只按 `source_label` 处理历史 `Wind`/`Wind Excel`，DM 近似、模板、数据包导入行不动；`schema_meta` 标记禁止二次缩放；拒绝直接改黄金库）。在隔离副本上验证：6.67661→66,766.1、300.0→3,000,000、DM 行不变、二次运行 `already_migrated`。

### 7.2 DM 逐笔成交口径

| 源字段 | 写入/保留 |
|---|---|
| `volume`（100 元面额张数×10） | `volume_wan = volume / 10`（成交面额万元） |
| `amount`（万元成交金额） | 保留在 `source_json.amount`，不再冒充面额 |
| `ytm` / `yte` / `yield` | 分别写入 `ytm_pct`、`yte_pct`、`display_yield_pct`；`yield_basis` 取与显示收益率匹配的口径（YTM/YTE/RAW），不再硬编码 YTM |
| `remainingTenor`（如 `51D+5.00Y`） | `workflow.dm_source.normalize_platform_tenors` 返回 `(YTM 期限, YTE 期限)`：两段相加为到期期限、首段为行权期限；`tenor_years` 取显示口径对应期限；`tenor_source="DM 同日平台期限"`；两套期限并存于 `source_json` |
| 估值同日 `valuationType=1/2` | 两口径各自保留 `remainingTenorYear`，不互相填充；推荐行作显示锚点，估值 `source_json` 记录 `ytm_years/yte_years` |
| 观测查询 | `_basis_tenors` 按口径读取 `ytm_years/yte_years`，YTM/YTE 利差各用各自期限（旧列仅作回退） |
| `volume="--"`/`amount="--"` | NULL，不伪造 0 |

实机 2228006.IB 2026-12-04 验证：`netPrice 100.2482`、`volume 350000`→`35000`、`amount 35086.87`→`source_json`、`yield 1.4301%`→YTE、`ytm 3.1955%`、`remainingTenor 51D+5.00Y`→YTM 5.1396/YTE 0.1396；估值 100.2426 / YTM 1.8448 / YTE 1.4411 / 期限 0.1397。

### 7.3 DM_ONLY 近似存量不再依赖不存在的字段

- 搜索响应与 `exact_bond` 不含发行规模；旧代码读取 `target["issueSizeWan"]` 只是测试夹具伪造的字段。现已移除夹具中的人工字段；只有本地主档 `bonds.issue_size_wan`（可信本地来源）或调用方显式 `issue_size_wan` 才写近似存量，缺失保持未知（不写行）。测试覆盖无规模→不写、可信规模→4 日近似行、之后精确 Wind 覆盖。

### 7.4 交易所多渠道聚合主键

- `dm_exchange_daily` 主键是 `(bond_code, trade_date)`；`exchange_daily_rows` 先按渠道分别对账，再按优先顺序（SH: `上交所`→`上固收`；SZ: `深交所`）对每日只选一条；选中的渠道写入 `source_json`，失败渠道不发布；不再依赖主键异常吞掉另一行。测试覆盖两渠道同时通过、首选失败回退、上固收独有、顺序颠倒。

### 7.5 导入引擎/执行器状态与可靠性

| 缺陷 | 修复 | 测试 |
|---|---|---|
| 运行前缺口已补齐，重算 SKIP 后项目停留在 RUNNING，方案 PAUSED_USER、completed_bonds=0 | 新增 `claim_bond`（锁内 PENDING→RUNNING，必须 RUNNING 方案）与 `skip_bond`（接受已领取的 RUNNING/PENDING，同事务更新 SKIPPED 与完成数） | `test_gap_closed_before_execution_becomes_skipped_and_plan_completes`（断言 provider 0 调用、SKIPPED、COMPLETED、completed=1） |
| 放弃/终态后迟到写入或状态改写 | 写事务内重读方案/项目状态；终态不可变；`commit_bond/skip_bond/mark_bond_failed/finish_plan/start/pause/resume/abandon/retry_failed` 全部 `BEGIN IMMEDIATE` + 条件 UPDATE + rowcount 校验 | `test_abandon_blocks_late_provider_commit_and_errors`、`test_commit_after_abandon_is_rejected_atomically`、`test_recover_interrupted_requeues_running_items_in_paused_plan` |
| 空壳主档/只有另一来源被当 DONE | 逐窗口校验：DM 每个缺口日期必须有估值，且各窗口非空；Wind IB/余额按各自缺口返回日期校验；最终统计只算业务表（排除 bonds），`EMPTY_BATCH_FOR_GAP` 失败可重试 | `test_master_only_provider_response_fails_bond_not_done` |
| Wind 两类缺口合并请求、交易所券请求银行间量价 | `WindProvider.transform_query(kind="ib"|"balance")` 分源；runner 分别按 `wind_ib_missing_dates`、`wind_out_missing_dates` 调用，交易所券不发 IB | `test_wind_provider_requests_only_the_requested_source_kind`、`test_dm_only_asks_wind_sources_independently_and_skips_exchange_ib`、`test_exchange_bond_never_requests_interbank_wind` |
| 派工失败留 RUNNING 无执行器 | `dispatch` 捕获线程启动异常返回 `DISPATCH_FAILED`；start/resume/retry/execute 路由在无执行器/派工失败时回退 `PAUSED_USER`；其他方案占用返回 409 `ANOTHER_PLAN_RUNNING`；零失败重试不改状态 | 路由既有测试 + 手动检查 |
| 异常原文进入错误/日志 | 新增 `services/error_text.py` 白名单 `safe_error`；计划 `error_message`、loop `last_error`、DM 测试/验证窗口响应均只输出白名单代码/固定文案；不再 `traceback.print_exc()` | `test_error_text_whitelist_never_echoes_external_secrets` |

### 7.6 Wind 驱动与量价异常

- **量价异常保留复核**：`b_dq_avgprice`/`b_dq_amount` 有效但 `b_dq_volume=0`（Wind 对 232680045.IB/2026-10-30 返回 0）→ `normalize_ib_day` 返回 `None`，不写 OK 也不写 NO_TRADE，缺口规划保持未确认、下次可重试；三指标稳定全空才写 `NO_TRADE`。
- **macOS**：AppleScript 超时抛 `WIND_STABLE_TIMEOUT`（`WindDriverUnavailableError`），稳定轮询支持稳定空单元格（`__BLANK__`），仅 `integer`/`real` 视为数值；每批返回行数校验，短响应整批标未确认（不按位置错配）；`_fetch` 按日期合并，缺日标未确认。
- **Windows COM**：`fetch_*` 自动 `_open`（CoInitialize + DispatchEx + Visible/DisplayAlerts=False + WDF.Addin + Workbooks.Add）；`_write_dates` 不再覆盖 A1 券码；公式引用 `$A$1`；`_stable_read` 返回 `(values, settled)`，要求 Excel `CalculationState==0` 且 cell_state 为 number/blank、连续 3 秒稳定，超时 `settled=False`；`verify_control` 在每类业务取数前调用；A1 券码/正控公式 `$A$1` 静态守卫。
- **实机复核**（macOS，2026-12-16 01:50）：`232480007.IB` 2026-10-30→106.9026/46000/49175.196（与黄金一致）；2026-11-25→105.8018995/8160/8633.435；`232680045.IB` 2026-10-30 量价→`None`（面额 0 保留未确认），余额原始 500.0→5,000,000 万元；`232480007.IB` 余额 300.0→3,000,000 万元；`149358.SZ` 余额 6.67661→66,766.1 万元（来自同日实机读取）。

### 7.7 中债官网曲线同步（实机验证）

- 官方树解析：`resolve_official_leaves(tree, families)` 按家族名唯一叶节点解析官方 ID（11 个家族全部唯一匹配，如中债国债 `2c9081e50a2f9606010a3068cae70001`），缺失/重名整次拒绝；查询走官方 ID，入库用本地 `curve_id`（哈希），不再用家族名冒充官方代码。
- 请求：每窗口将正控日加入同一次 `searchYc` 日期列表（每 6 日一片），周末过滤；窗口起点前最近一个所有家族都有基线的已存日期作正控日（`_control_day`），不再固定用 `start-1`（可能是休市日）。
- 正控：按家族校验该日所有基线期限；`workflow/curve_chinabond.py::check_control` 容差放宽到 `0.0005` 以适配黄金库部分节点 3 位小数舍入（如 1.683 vs 官网 1.6829），真正偏离（≥0.001）仍拒绝；无基线/单家族缺基线/基线不符均拒绝整批。
- 完整性：窗口内中间缺日整次拒绝；仅末尾尚未发布的日期（如今日凌晨）允许缺失且不写行/不推进覆盖；全部缺失拒绝。
- 实机（隔离副本，公开 HTTP，无 Wind）：`start=2026-11-27, end=2026-12-16`，control_day=2026-11-26，1 窗口 11 家族新增 **1339** 节点，覆盖到 2026-12-15；`start=2026-10-13, end=2026-12-16` 65 天 3 窗口新增 **3319** 节点，总数 5332→8651，覆盖到 2026-12-15。正控日 2026-11-26 中债国债 1/3/5/10Y=1.1817/1.2202/1.3321/1.5912 与冻结节点逐位一致。默认窗口改为从已存覆盖次日开始（不超过 65 天）。

### 7.8 其他业务边界与安全

- **多令牌合并**：`EstimatePayload/CreatePayload` 新增 `selection_tokens` 列表，前端保留所有确认令牌并一并提交；`_resolve_bonds` 合并核验每个新券；移除一只券不会丢其他券令牌。
- **后缀券码匹配**：`resolve_tokens` 对带市场后缀的输入只做完整代码匹配（`240531.SH` 永不命中 `240531.SZ`，也不落回模糊结果）；裸数字/名称仍可重名候选。
- **预估失效与移出重算**：`ImportPage` 用 `estimateStamp = 名单+日期+通道+补缺` 绑定预估；任何名单/日期/通道变化清空预估并递增序号丢弃迟到响应；步骤 3 移出一只券后自动重算，移出最后一只回步骤一；`确认执行` 要求 `estimateValid`；失败提示并回步骤一保留输入。
- **DM 业务授权状态**：`dm_status` 新增 `business_verified`（绑定当前会话指纹 `_session_fingerprint`）；`health.available` 只有配置+会话+真实业务读取验证三者齐全才为 true；业务探针估值 0 行判失败（`BUSINESS_READ_EMPTY`）并清除会话；保存/清除凭证、切换账号/会话均清空验证状态与 auth-browser（阻止旧窗口迟到回写）；`settings` 清除后重新 GET 完整状态，不合并旧 `health`。
- **错误脱敏**：DM 搜索/解析 502、测试连接、验证窗口、计划错误均为白名单代码 + 固定中文消息；`_session_fingerprint` 仅内部使用不返回。
- **模板/UI 说明**：Wind 模板说明补「面额、金额与存量均为万元」；设置卡会话状态区分「已通过真实业务读取验证 / 尚未验证」。

### 7.9 第三轮新增/修订测试

- `tests/backend/test_dm_source_contract.py`：新增交易所多渠道优先级、带后缀不跨市场、DM_ONLY 无伪造 issue_size、YTE 口径、观测按口径期限等反例；修订成交面额/双期限/各口径估值断言。
- `tests/backend/test_dm_only_end_to_end.py`：新增“本地可信发行规模→近似存量”用例，修订无规模时不写近似行。
- `tests/backend/test_import_runner.py`：新增缺口已补齐→SKIPPED→COMPLETED、放弃阻断迟到写入、空壳主档失败、Wind 两类缺口独立、交易所券不请求银行间量价。
- `tests/backend/test_import_engine.py`：新增暂停方案内 RUNNING 项恢复、放弃后 commit 拒绝、终态不可逆断言。
- `tests/backend/test_wind_drivers.py`：新增存量亿元→万元、面额 0 保持未确认、Windows A1/正控静态守卫、余额迁移脚本按来源且幂等、WindProvider 按 kind 分源。
- `tests/backend/test_wind_template.py`：新增官方叶节点 ID 解析与正控日请求、末尾未发布日不推进覆盖、单家族缺基线拒绝。
- `tests/backend/test_api_security.py`：新增业务授权绑定会话指纹与清除失效、错误文本脱敏白名单。
- `workflow/curve_chinabond.py`：正控容差适配黄金库 3 位小数舍入（0.0005），真实漂移仍拒绝。

### 7.9 回归结果（2026-12-16）

| 项目 | 结果 |
|---|---|
| 后端 pytest | **162 passed / 2 skipped**（新增 20 个左移反例与回归） |
| 前端单测 | **97 passed** |
| 主 E2E | **47 passed** |
| 双构建 | `build:local`/`build:cloud` 通过 |
| 黄金样本 | SHA-256 `320a72d35c404ae9e229d281c7dd88dc38a62046d7f4588f5bcfbaa679a77589`（未改动） |
| 真实用户库 | 未触碰（mtime 仍 2026-12-13 14:09） |
| 实机 DM | 2228006.IB 2026-12-04 单日实采：1 估值、11 逐笔；字段/期限/口径见 §7.2 |
| 实机 Wind（macOS） | 见 §7.6 |
| 实机中债官网 | 见 §7.7（20 天与 65 天均成功） |
| 正式包 | 见 §7.10 |

### 7.10 第三轮打包与安装包

- 重建冻结 Sidecar（23 MB）与 `.app`（29 MB）；`scripts/sign_macos_bundle.sh` 验收 `codesign --verify --deep --strict` 通过；`Info.plist` 含 `NSAppleEventsUsageDescription`。
- 最终 DMG：`.tmp/dmg-final/Bond Observatory_2.0.0_aarch64.dmg`，sha256 `26fbd6bd5a0d04a981c009bd3938101dc93ba0eecf1e1abc99ef42bb564e933c`；挂载校验签名通过、内外主程序 `cmp` 逐字节一致。
- 三次启停：全部 `exit 0` / `health ok` / 24 券 / 残留 sidecar 0（`scripts/desktop_app_smoke.py --count 3`）；一期总检使用最终 `.app` 重新执行：**Overall PASS，12/12，无 SKIP**（`.tmp/phase1-acceptance-report.json`）。

### 7.11 仍未验证（不得视为通过）

1. **Windows COM**：A1 修复、CoInitialize/Uninitialize、DispatchEx、WDF.Addin、`$A$1` 正控均只有静态/替身测试，需 Windows + Excel + Wind 实机跑一次。
2. **无 Python 净机、Apple 公证、Windows 打包**：未验证；本机为 ad-hoc 签名。
3. **Wind `232680045.IB / 2026-10-30` 面额 0**：Wind 返回 0 而价/额有效，现保持未确认（不写 OK，缺口保留）；需向 Wind 确认源数据，或人工在模板/复核后置答案。
4. **DM 发行人券列表**：搜索接口无分页游标，受限 `pageSize`，界面标注 `truncated`。
5. **`brokerPermissionSet`**：当前账号为空列表；有经纪权限限制账号的过滤语义未验。
6. **`2026-12-16` 当日曲线**：查询时为凌晨，官方尚未发布，覆盖正确停在 2026-12-15；当日发布后再次同步即可补齐。

---

## 8. 第四轮修订（2026-12-16）· macOS 正式包与数据可靠性闭环

交付依据 [`2026-12-16-phase2-macos-repair.md`](../plans/2026-12-16-phase2-macos-repair.md)。本轮从第三轮实际工作区增量修订，保留一期 UI、四步向导和全部既有成果；受保护黄金样本与真实用户业务库未修改（黄金 SHA-256 仍为 `320a72d3…a77589`，用户库 mtime 仍为 2026-12-13 14:09:51）。

### 8.1 余额单位与历史兼容（A1～A3）

- **集中式单位判定**：新增 `backend/app/services/balance_units.py`。按记录身份（冻结黄金样本的 code/date/value/label/timestamp）、换算切点时间（`2026-12-16T00:00:00Z` 前后）和显式换算标记分类为 `scale` / `current` / `other` / `pending`，**不再凭 `Wind` / `Wind Excel` 标签整批缩放**，也不凭数值大小猜测。证据不足的行列为待核、不缩放，并在查询分母中以 `source_label NOT LIKE '待核%'` 排除。
- **迁移脚本** `scripts/migrate_balance_units.py`：默认 dry-run；拒绝黄金路径/符号链接/硬链接；`--apply` 在 `BEGIN IMMEDIATE` 中按同一判定重新核对（预计与实写不一致则整笔回滚），逐行记录前后值；为无法判定版本的行加 `待核：` 前缀；写入 `schema_meta`（`balance_unit_version=wan_v2`、`balance_unit_origin`、`balance_wan_unit_migration_v2`）防止二次缩放。隔离副本验证：`149358.SZ` 6.67661 → 66,766.1 万元、`232480007.IB` 300.0 → 3,000,000 万元；同标签新万元行、模板行、DM 近似行不动；未知来源行进入待核；故障注入整笔回滚；第二次执行 `already_migrated`。
- **冷启动与包流转**：`bootstrap_cold_start` 保留黄金原件与字节一致复制契约，并在旁边写入新副本来源标记（`.observatory-cold-start.json`）。仅带该标记的全新运行副本在首次业务读取前由 `create_app` 调用 `maybe_convert_frozen_copy` 一次性版本化转换；历史工作库和外来包没有标记，不自动整库转换。包导出将来源库的 `balance_unit_version` 写入 `schema_meta`（sqlite 与 xlsx 元数据 sheet），预检返回 `unit_version` / `unit_warning`，抽屉显示单位版本提示；普通包同键冲突仍不覆盖。历史库/外来旧包保持原值并显式提示待处理。
- **实机与查询验收**：隔离冷启动副本中读取 `149358.SZ / 2026-11-26` 得到 66,766.1 万元；`232480007.IB / 2026-11-25` 面额 8,160 万元 / 存量 3,000,000 万元 => 换手率 **0.272%**（通过实际 `/api/observatory/basket/query` 断言）；CSV 导出与再次启动同口径；工作簿、排序、行权余额与看板共用同一列。`scripts/build_golden_fixture.py` 仅补充历史口径说明，不重建受保护资源。
- **收益率与期限（A3）**：`dm_provider` 用源字符串小数位精度匹配 `yield` 与 `ytm`/`yte`：两者都不匹配时保留 `RAW` 与真实显示值（如 YTM=3%、YTE=1%、显示=1.8%），不按距离强制选中；单边匹配才定 YTM/YTE。`RAW` 的 `tenor_years` 为空且查询层不回退为另一口径（`spreadEligible=false`）。`volume/10` 面额万元与 `source_json.amount` 金额万元独立保留。

### 8.2 采集与补缺完整性（B1～B5）

- **Wind 短响应与严格状态**：`wind_mac._fetch` 校验每批返回行数；短批次标记 `confirmed=False`，不再将缺失行映射成 `__BLANK__` 或后移日期。`normalize_ib_day` 仅接受显式来源依据（`no_trade_basis` / `status=no_trade`）或稳定完整空白为 `NO_TRADE`（三列 NULL）；三项数值全 0 本身不判无成交；负值、部分缺失、价/量/额大于 0.5% 的不一致、未确认/超时均返回 `None`（保持缺口可重试）。`232680045.IB / 2026-10-30` 价 100.122、金额 3,324,050,400 元、面额 0：保留待复核，不写 OK/NO_TRADE，也不反算 332,000 万元。
- **macOS 正控与降级类别**：`MacOsAppleScriptWindDriver` 对真实驱动在取数前做正控，采用可靠样本 `232480007.IB / 2026-10-30`（106.9026 / 46,000 / 491,751,960 元；不把异常样本当唯一正控）；注入 runner 的测试缝不触发真实 Excel。正控失败抛出 `WindControlError`，与 `WindUnavailableError` 区分。runner 只在 `driver=none`/无驱动时降级；已安装驱动健康失败、正控失败、超时均记为券失败并明确错误码 `WIND_DRIVER_UNAVAILABLE`，不伪装成功；仅补 Wind 的 `WIND_GAP_ONLY` 无驱动时失败 `WIND_DRIVER_ABSENT_FOR_GAP`，不重采 DM、不写空批次成功。
- **模板与驱动共用校验**：`wind_template_importer` 统一 `OK` 规则为均价/面额/金额三项全为正且价额量一致（与驱动一致），`NO_TRADE` 三列必须空；拒绝负值、部分值及不一致；CSV 流式限额 20MB/20 万行/16 列，XLSX 工作表数、列数与行数上限并在超限前流式终止；模板说明明确 `wind_interbank_daily` 仅限 IB、`historical_outstanding` 可含交易所券。预检/提交事务内再次核对债券存在并拒绝缺失；过期阈值 `>=900s`，过期条目回收；新增 `DELETE /api/import/wind-template/preview`，新预检、换文件、关闭抽屉均使旧预览失效。
- **日历覆盖**：`gap_planner` 对每市场逐日核对 `market_calendar`，缺一段或全段缺失抛出带市场与缺失区间的 `GapPlannerError`（提示先同步或补录日历），不再用周一到周五猜测；已知休市日跳过，但返回 `calendar_coverage` 信息。规划结果携带 `dm_coverage_known` / `dm_coverage_note`、`dm_review_dates` 与原因；复核日期仅来自持久化断点的分页中断/部分导入证据，零成交本身不推断缺采。
- **中债曲线**：`ChinaBondProvider.transform_data` 先按家族汇总全部 31 天窗口，再逐家族/逐应发布日/逐登记期限验证：空 `seriesData`、仅部分期限、前窗末尾缺日后窗恢复均失败且不推进覆盖；只有整体请求末尾未发布日期可留空（如 12-16 早间）；登记覆盖仅取各家族共同完整覆盖边界。`curve_sync.stored_coverage` 改取各家族最早覆盖边界，不再以全表最大日期跳过落后家族；服务层拒绝任一家族空节点。设置页文案与默认区间提示同步，超 65 天提示分批。

### 8.3 执行、恢复、设置与跨页联动（C1～C5）

- **进程级单一执行权**：新增 `backend/app/services/executor_guard.py` 使用 OS 级 `flock`/`msvcrt` 锁（进程退出自动释放，无残留锁）。`create_app` 先取得独占权，成功才执行 `recover_interrupted`；第二实例/第二进程不回收活跃任务，其 runner 为 `enabled=False`，派工返回冲突码 `ANOTHER_INSTANCE_ACTIVE`。真实子进程持有锁的跨进程反例测试通过。
- **派工补偿与终态不可逆**：统一 `_dispatch_plan`；`DISPATCH_FAILED` / `ANOTHER_PLAN_RUNNING` 时把刚转入 RUNNING 的方案回退为 `PAUSED_USER`，可找到可恢复；`DRAFT` 可恢复/放弃，终态拒绝所有改写。`ANOTHER_PLAN_RUNNING` 不再让方案悬空 RUNNING。
- **断点与中断分类**：`_pause` 在 PAUSED 状态下也回收遗留 `RUNNING` 项；手动暂停撞上授权异常时先落 `PAUSED_CAPTCHA` 并把在途券退回 `PENDING`（无孤儿 RUNNING）。连续网络错误/`DmError(API_UNAVAILABLE)` 归类 `NETWORK_INTERRUPTED` 全局暂停并退回在途项；`DmError(PERMISSION_DENIED)` 单独 `DM_PERMISSION_DENIED`，标记该券 FAILED 并停住，不自动重试全部券；单券一般失败继续后续券。runner 每券提交后通过 `on_write` 失效 `meta_cache` 与 basket cache。
- **设置状态**：保存凭证明示「已保存，待验证」，只有当前账号真实业务读取成功才显示连接正常（`business_verified` 绑定会话指纹）；增加「保存并测试连接」；清除凭证二次确认（取消不请求），清除后拉取最新状态；账户切换/清除使旧验证失效。授权窗口后台线程在超时后自动回收（代次号防旧线程覆盖新窗口）；错误响应与持久化错误仅输出白名单代码。
- **壳层单一观察器与跨页**：`DesktopShell` 持有 `useActivePlan` + 按方案 ID 每秒轮询的 `useImportPlan`；所有页面顶部显示在途方案横幅与「返回在途方案」，侧栏导入项显示运行/待处理状态点；回到导入页由壳层状态恢复步骤四。导入页无壳层时回退本地 hook。运行中 `开始新方案` 禁用，放弃/删除草稿前显示已提交与剩余数确认框。每券仅在新 DONE 且 `checkpoint_json.changed_tables` 非空时递增数据版本（暂停、放弃、终态也处理已提交尾批），看板/工作簿/目录/包范围随之失效刷新同时保留当前选择、区间、页码与分析篮。`useImportPlan` 手动刷新不叠加定时器。模板预检后写入文件即失效。

### 8.4 主体选券与执行前预估（D1～D6）

- **主体身份**：`POST /api/import/search/bonds` 支持 `{issuer_full_name, com_uni_code}` 或 `{tokens}` 二选一（同时或都缺返回 422）。`DMProvider.search_issuer_bonds` 逐行校验 `comUniCode` 与 `fullName` 精确匹配，混入同名子公司/兄弟主体时计入 `mismatched_rows` 并剔除，不能把关键词前 N 条视为主体全集；达到 `pageSize` 上限时 `truncated=true`、`complete=false` 并提示可用批量粘贴补录。获授权实机探测：成都成华国资经营投资有限责任公司（`comUniCode=10258680`）返回 7 个候选（默认行权筛选 1 只：`102583882.IB 3.75Y+5.00Y`；切到期口径 5 只）。DM 搜索接口无发行人分页游标，源受限说明保留。
- **名单与新券**：支持完整代码/简称粘贴，带市场后缀仅精确匹配完整代码；200 个粘贴输入逐项解析并以 `(code,market)` 去重。重名条目必须单选或明确排除，未识别条目必须更正或明确排除，未处理禁止加入。每券确认凭据存入多令牌集合 `selection_token`/`selection_tokens`（容量扩至 200），移出时调用 `/selection-token/prune` 只保留仍在名单的新券凭据；失效/过期令牌报明确错误。执行阶段传递确认的 `expected_com_uni_code`/`expected_bond_uni_code`，`DMProvider.transform_data` 在产生任何行前比对唯一编号，不一致抛 `IDENTITY_CONFLICT_*` 零写入。新券身份补齐规模、起息、到期、行权/永续标志、原始复合期限、评级及来源，计划规划按真实存续期裁剪。
- **筛选与含权口径**：`filter_candidates` 服务端先筛后分页。默认仅存续、全市场、剩余期限严格 `>1年`（按未四舍五入年值比较）、无上限、中债估值不限；含权券默认行权/YTE，可切到期/YTM，普通券始终到期口径；市场多选、期限与估值支持单边/双边与清除重置、节点日期、成交量、成交天数、存续状态筛选；缺值单列且不按 0 参与区间比较。固定五行夹具验收（`13D+2.00Y` 两只、`120D+2.00Y` 两只、`3.75Y+5.00Y` 一只）默认行权命中 1 只、切到期命中 5 只；清除期限设估值 1.50–1.60 时 `184185.SH` 按行权入选、切到期排除。前端修改关键词立即取消主体确认并作废旧响应，不清空已加入成员；未识别人工确认按输入分组。
- **预估与确认**：`gap_planner.estimate_plan` 扩展返回 `estimated_rows`、`estimated_bytes`、`dm_seconds`、`wind_seconds`、`estimated_seconds`、`attempted_bonds`、`risk_level`、`estimate_basis`，逐券返回简称、通道、预计行数与耗时；`>500` 只或 `>1800` 秒 HIGH，否则 `>=250` 只或 `>=900` 秒 WARN。固定参数测试：200 只按 32 FULL / 108 INCREMENTAL / 20 WIND_GAP_ONLY / 40 SKIP -> 实际待采 160；63 分钟（DM 18m + Wind 45m）-> HIGH。预估只读，移出即时重算并清理忙碌态、迟到响应丢弃、非法/倒置日期不发请求；全 SKIP 显示已完整并禁用确认；确认框复列通道/区间/名单/风险，取消零写入；只允许当前有效快照启动一次。UI 保留四步、双主题、既有表格与按钮层级，新增控件沿用共享样式。

### 8.5 打包、验收与结果

- 受保护黄金样本 SHA-256 保持 `320a72d35c404ae9e229d281c7dd88dc38a62046d7f4588f5bcfbaa679a77589`，未修改；真实用户库 mtime 保持 2026-12-13 14:09:51，未触碰。
- **后端**：`python -m pytest tests/backend -q` -> **194 passed, 2 skipped**（跳过为需要 `BOND_OBS_SIDECAR_BIN` 的 opt-in sidecar 生命周期测试与压力测试；已单独设置 `BOND_OBS_SIDECAR_BIN` 跑通 `test_sidecar_lifecycle.py` 2 passed）。
- **前端单测**：`npm --prefix site/app test` -> **101 passed**。
- **主 E2E**：`npx playwright test --config=playwright.config.mjs` -> **51 passed**（离线源显式标注 `BOND_OBS_OFFLINE_SOURCE=1`，真实源证据见 8.6）。
- **50k 压力 E2E**：`playwright.stress.config.mjs` -> **6 passed**；IB 筛选 16,674 只，SQL / API `filtered_codes` / 下载文件三方券码集合一致（`SCOPE_50K_EVIDENCE`），全库下载 50,000 只对照。
- **双构建**：`npm run build:local` 与 `npm run build:cloud` 均成功退出 0；云端产物零本地导入/凭证/管理入口（现有隔离扫描通过）。
- **正式包**：PyInstaller 冻结 Sidecar 24,166,896 字节；Tauri `.app` 29.40 MiB；`scripts/sign_macos_bundle.sh` 签名后 `codesign --verify --deep --strict` 通过；`NSAppleEventsUsageDescription` 已进包并 `plutil -extract` 读出。DMG：`.tmp/dmg-final/Bond Observatory_2.0.0_aarch64.dmg`，SHA-256 **`315470f0c27c48c1672a8152cb1ea7b2a9328bbdafc5ec262a42385e615ee498`**；挂载镜像内 `.app` 签名通过、主程序与 Sidecar 与构建目录逐字节一致。
- **三次启停**：`scripts/desktop_app_smoke.py --count 3` 全部 `exit_code=0`、`health_status=ok`、`bond_count=24`、`remaining_sidecars=0`。
- **一期总检**：`scripts/verify_phase1_acceptance.py --app ...` -> **Overall: PASS**，报告 `.tmp/phase1-acceptance-report.json`（仅作为一期基础门槛，不替代二期七项矩阵）。

### 8.6 二期验收矩阵（macOS）

| 计划编号 | 场景 | 实际结果 | 结论 |
|---|---|---|---|
| AC-01 | 发行确认、跨批粘贴、预估移券、DM 新券首采、重跑零增量、工作簿/看板对账 | 离线 E2E 闭环 10 项通过；实机授权 DM 主体探测 7 候选/默认行权 1/到期 5，单日估值读取 28 行（第三轮已授权小样本），本轮新增主体/筛选/预估/确认 E2E | PASS（离线全链 + 授权小样本；真实新券跨日全流程待人工在正式包操作） |
| AC-02 | Mac 实机量价/余额原值、单位、落库、换手率；短响应与异常日不记完成 | 实机 Wind 正控 `232480007.IB 2026-10-30` = 106.9026/46000/491,751,960 元；`149358.SZ` 余额 6.67661→66,766.1 万元；`232480007.IB 2026-11-25` 面额 8160 / 金额 8633.435 / 均价 105.8018995；异常日 `232680045.IB 2026-10-30` 保持未确认；冷启动副本换手率 0.272%；短响应/全 0/负值/矛盾测试通过 | PASS（macOS 实机小样本） |
| AC-03 | DM_ONLY → 近似 → Wind 部分补齐 → 精确 → 重跑零重复请求；中债跨窗口同步 | 离线端到端断言近似升级与精确覆盖；Wind-only 无驱动失败保留缺口；银河/中债测试覆盖跨窗口家族完整性与落后家族起点；第三轮实机 65 天 3 窗口 11 家族 3319 节点证据保留 | PASS（离线 + 既有实机曲线；本轮未新增真实 DM 多日采集） |
| AC-04 | 人工验证与全局中断两条路径保留前两券，恢复仅跑后三券 | CAPTCHA 暂停与断点重入测试、5 券完成 2 券强退重启仅后 3 券测试、网络中断/权限拒绝分类测试通过 | PASS（隔离库与控制模拟；真实人工验证流程第三轮已验 28 行读取） |
| AC-05 | 并发创建、双实例、暂停恢复、派工拒绝、放弃后新建、前端禁建与后端冲突 | 跨进程 flock 测试、第二实例不回收测试、派工拒绝回退 PAUSED_USER、终态不可逆、放弃确认框、active 检查前禁建 E2E 通过 | PASS（macOS 隔离） |
| AC-06 | 模板混入未知券零写入、合法补缺、重复跳过、近似升级、过期预检 | 模板双向未知券/合法补缺/过期 900s/预检后删券/换文件失效/OK 完整性 与驱动一致性测试通过；E2E 抽屉验证拦截、写入、下载 | PASS（离线隔离） |
| AC-07 | 双主题主体候选、预估风险、进度恢复、设置、模板及跨页刷新、发布包隔离 | E2E 主套 51 项（含双皮肤截图 30–36、跨页横幅、设置确认框、Issuer 筛选、预估风险）通过；云端构建隔离扫描通过；正式包三次启停与签名通过 | PASS（macOS 离线 + 发布包） |

### 8.7 本轮新增/扩展测试

- 新增 `tests/backend/test_balance_unit_compatibility.py`（6）：同标签混合版本、未知来源待核、DM/模板不动、路径别名拒绝、故障回滚、冷启动一次转换、历史库不自动转换、包元数据与同键不覆盖、待核排除分母、API 换手率 0.272% 与 CSV/重启同口径。
- 新增 `tests/backend/test_round4_b_integrity.py`（11）：Wind 短批次缺失保持未确认、三项全零非自动无成交、负值/价额矛盾拒绝、正控样本与失败、驱动类别区分、Wind-only 无驱动失败、日历缺段定位、模板统一完整性/过期回收/未知券、曲线内部缺日/部分期限/空序列及落后家族起点。
- 新增 `tests/backend/test_round4_c_control.py`（6）：真实跨进程执行锁、第二实例不回收、暂停撞授权回收在途项、权限拒绝单次停住、派工拒绝回退与终态不可变、写后通知 changed_tables。
- 新增 `tests/backend/test_round4_d_selection_estimate.py`（9）：主体精确身份与过滤器、五行含权夹具默认/到期、清除期限与估值区间、RAW 三值口径、RAW 查询层不回退、200 输入去重、身份冲突零写入、200 只预估阈值与 63 分钟 HIGH。
- 扩展 `test_wind_drivers.py`、`test_wind_template.py`、`test_dm_source_contract.py`、`test_import_runner.py`、`test_import_engine.py`、`test_api_security.py`、`test_golden_fixture.py`、`test_live_http_transplanted.py`、`test_package_io.py`、`test_balance_unit_compatibility.py`。
- 前端新增 `site/app/tests/import-shell-refresh.test.mjs`（4）；扩展 `phase2-import-wizard.spec.mjs`（10）、更新 `phase2-screenshots.spec.mjs`、`phase1-stress.spec.mjs`（6）、`phase1-export-scope.spec.mjs`、`dataset-sidebar-count-refresh.spec.mjs`、`phase2-wind-template.spec.mjs`。

### 8.8 仍未验证 / 需人工参与

1. **Windows COM 实机**：Windows 全部后置；`wind_win.py` 仅静态/替身测试（本机正控常量已同步修正为异常样本不唯一）。
2. **真实 DM 完整新券流程**：本轮实机仅做小样本主体/估值契约核对（未重新跑多日新券采集或真实人工验证窗口）；正式包的完整真实采集仍需用户本人授权并操作 DM。
3. **真实中债 65 天重跑**：本轮保留第三轮真实 3 窗口结果，未重复请求公开接口；`12-16` 当日曲线在早间尚未发布，覆盖停在 `12-15`，需稍后重跑。
4. **无 Python 净机、Apple 公证、Windows 打包**：未做；本机为 ad-hoc 签名。
5. **迁移真实用户工作库**：按约束未执行；需用户明确授权后用 `scripts/migrate_balance_units.py` 先在隔离副本 dry-run 核对，再备份后 `--apply`（旧 Wind 行 6717 条将转为万元并标记，DM 近似 1 条不动，待核行不缩放）。
6. **`232680045.IB / 2026-10-30` volume=0 异常**：保持未确认可重试，需向 Wind 确认或经模板/人工复核补录（禁止反算写入）。
7. **DM 发行人券列表分页**：源搜索接口无分页游标，达到上限时明确 `truncated=true` 并提示粘贴补录（本轮实机主体 9 条未触发截断）。


## 9. 第五轮修订（2026-12-16～17）· macOS 正式主体明细、估值缺失三态与任务交接

交付依据 [`2026-12-16-phase2-macos-round5.md`](../plans/2026-12-16-phase2-macos-round5.md)。以第四轮实际工作树为基线增量修订；黄金原件 SHA-256 保持 `320a72d35c404ae9e229d281c7dd88dc38a62046d7f4588f5bcfbaa679a77589`，真实用户库 mtime 保持 `2026-12-13 14:09:51`，未操作旧用户库迁移。

### 9.1 正式主体来源核实（§1，AC-01）

- **页面与接口**：授权账号进入 成都成华国资经营投资有限责任公司（`comUniCode=10258680`）→「流通中债券」页签（`#/bond/detail/issuer/10258680/circulation-bonds`，页内「债券明细」子页签选中 `aria-selected=true`）→ 正式接口 `POST /onshore-bond-service/api/bond/circulation/bond/detail/page`，无关键字证券搜索。
- **页面与字段证据**：脱敏截图 `docs/superpowers/acceptance-screenshots/round5/source-issuer-detail-chengdu.png`、DOM/表头/三行对应 `source-issuer-detail-chengdu-dom.json`、请求体 `source-issuer-detail-requests.json`、冻结集合 `source-issuer-detail-frozen-summary.json`。
- **核对结果**：成华主体接口 `total=3`，券码 `102583882.IB / 2280167.IB / 2180529.IB`，与页面「存续3只」及 3 个可见行一致；中国银行（`10006784`）`total=210`、`pages=5`（`pageSize=50`），逐页取齐 210 条、0 重复、全部 IB，与页面「存续210只」一致。请求体默认 `bondStatus=[17]`（存续）、`crossMarketDedupStatus=1`、`secondMarkets` 页签枚举 CIB=3/SSE=2/SZSE=1/BSE=78、`publicOfferings` 公募=1/私募=0、`bondTypes=[]`，`pageNum/pageSize/pages/total/hasNextPage` 为分页终止依据。
- **字段映射**：`bondCode/bondShortName/comFullName/comUniCode/bondUniCode`（身份）、`issueScale`（亿元→万元）、`issueTenor`、`remainingTenor`（原始复合期限）、`interestStartDate/issueStartDate/listDate/maturityDate/exerciseDate`、`cbYte/cbYtm`（中债行权/到期估值，`--`/空串为源端空值，缺失字段为未查询，不可解析值为提取失败）；**该明细无估值日期字段、无成交量/成交天数**，源估值日标为「源端估值日未知」、成交量/天数仅显示本地观测或「未观测」，不造 0。
- **索引实现**：新增 `backend/app/providers/issuer_pool.py` 只读该正式接口；`DMProvider.search_issuer_bonds` 委托该模块；`POST /api/import/search/issuers` 改为仅返回主体候选（`search_issuers_only`），关键词证券结果不进入主体券池。主体快照 `issuer_snapshot.py` 按（主体、源日期、传输通道）缓存：同主体切筛选/翻页不重复读取，`refresh=true` 手动刷新；全主体明细一次读取 2 页/5 页并校验 `total/pages/pageNum/hasNextPage` 与身份，短页/分页变化显式 `complete=false`，空主体 `total=0,pages=0` 完整返回。
- **本地关联与 SQL 次数**：新增 `backend/app/services/issuer_context.py`，仅对静态筛选后的候选代码参数化分块查询（≤500 码 5 条语句：统计窗口、master、as-of 最新估值、覆盖范围、成交量/成交天数）；统计期统一为节点日期前 20 个开市日（`obs_window`），缺失保留 `None`。24 券与 5 万券实测：相同 5 条语句、没有 `SELECT * FROM bonds` 与不相关估值扫描；`round5-performance-evidence.json` 记录 210 条中国银行明细在 24 券/5 万券库冷/热耗时（context 4.66/3.48ms cold、0.45/0.42ms hot，issuer_search 5.22/4.37ms cold、4.16/3.95ms hot；一次读取 2 页）。
- **筛选、排序、分页**：默认存续、全市场、剩余期限严格 `>1年`（未四舍五入年值；含权默认行权/YTE，可切到期/YTM，普通券始终到期）、估值不限；估值区间仅按所选口径的源当前值参与并区分源空/未查/提取失败（`yield_source_empty / yield_not_queried / yield_extract_failed`）；成交量/成交天数用本地统一统计窗口并区分缺失；`node_date` 为截至节点日的本地观测日 as-of 判断（无本地观测计入 `missing.node_date`，不再与最新估值日做严格相等）；筛选后再排序分页；排序支持代码/期限/估值/成交量/成交天数/到期日与升降序，缺值恒排最后。Switch 主体保留已加入名单，输入变更清空主体确认并丢弃旧响应。

### 9.2 估值缺失三态与 review_only（§3，AC-01/03）

- **源状态**：`dm_provider` 逐字段区分 `not_queried`（字段缺失）、`source_null`（`--`/空）、`extract_failed`（解析失败）；`transform_data` 的 `valuation_evidence` 记录窗口完整性、逐日状态与 `confirmed_empty_dates`/`failed_dates`。窗口整窗零行确认全部交易日为空；部分返回时对未返回交易日逐日单日复核，确认零行记为显式空、提取/算错抛 `DmError` 不被当空值。
- **提交与分源**：`import_runner` 对每窗口分别验证：`dm_missing_dates` 需估值行或显式空确认；`dm_review_dates`（仅断点证据）接受估值/逐笔任一回答或显式空；修复原 `review_only` 从 `dm_missing_dates` 取再排除导致恒空的问题；中间日提取失败整券零写入保留历史并标 FAILED；合法确认空日不算失败且写入其他有效日期。检查点保存 `confirmed_empty_dates`、`partial_valuation_dates`、`extraction_failed_dates`、`dm_complete_through`。
- **新券与生命周期**：`gap_planner` 以「上市日（缺则起息日）」起裁定期望窗口（`dm_listing_date/dm_expected_from`）；窗口在上市前返回 SKIP；`outside_life/no_trading_days` 显式标注；新券零业务行（仅有主档）按 `NO_BUSINESS_ROWS_FOR_NEW_BOND` 失败，不写空壳主档；旧券长期无估值仅显示覆盖未知（缺完整性证据），不按券龄推断失败；`validation` 与 `valuation` 新字段随 `selection_token` 与 `bonds.extra_json` 传递。
- **测试**：`test_round5_valuation_states.py`（6）：上市晚于起息裁剪、三态与源空、仅有 YTM 时到期可用而默认行权缺值、review-only 独立检查且仅逐笔可满足、5 日两空三有写入 3 行并记录检查点、中间提取失败零写入且保留历史。`test_round5_delivery.py` 含 5 券完成 2 券后网络/验证暂停恢复仅请求剩余 3 券。

### 9.3 预估、确认与观察器（§4，AC-01/07）

- **按源批次计费**：`gap_planner.estimate_plan` 改为 DM 按连续缺口窗（20 日/窗）+ 启动开销、Wind 按 20 行/批 + 启动/正控开销计费；`*_seconds_override` 表示整源总耗时，按各券实际窗口/批次数分摊（不再每券累加整批总耗时）；优先本机同市场历史密度（`local_history`），否则默认标明默认参数与 0.7–1.5 估算范围。200 只 32 FULL/108 INCREMENTAL/20 WIND_GAP_ONLY/40 SKIP（不同券码、DM_WIND 通道）测试：待采 160、DM 1,080s + Wind 2,700s = 3,780s、HIGH；全 SKIP 时 DM/Wind 耗时与启动均为 0。
- **快照绑定**：`/estimate` 返回 `estimate_fingerprint`；`/plans` 携带时校验同一名单/日期/通道/补缺开关，不一致 409 `ESTIMATE_STALE`；全 SKIP 方案 `/start` 不派工、`zero_startup=true` 直接 COMPLETED；前端将 fingerprint 随创建提交。
- **单活观察器**：`useImportPlan`/`useActivePlan` 使用模块级 FIFO 观察通道（同一时刻至多一个观察 HTTP 在途，手动刷新复用/排队，不叠加定时器，终态停止，回调经 ref 稳定避免重渲染重启）；E2E 主套与慢请求、跨页、双主题夹具通过。

### 9.4 第四轮遗留可靠性（§5，AC-02～06）

- **余额分母**：图览 `get_selection` 的 `quantities.balance` 仅由经核实精确行（`is_approx=0` 且非 `待核`）填充；近似行放 `balanceApprox`、待核行放 `balancePending`，不冒充精确分母；缓存聚合与内联回退统一排除 `待核%`。`test_round5_delivery` 校验缓存/内联换手率一致与 `8160/3000000=0.272%`。
- **任务交接**：`ImportRunner` 新增 `_stopping`/`EXITING` 派工拒绝、`begin_exit/wait_for_exit/worker_alive`；`executor_guard` 增加 exiting 标记；`pause` 通知 worker 退出，`resume` 等待原 worker 退出后才允许恢复，退出中修改请求返回 409 `EXITING`；非所有者对 `pause/resume/retry-failed/abandon/start` 全部 409 `ANOTHER_INSTANCE_ACTIVE`；凭证保存/清除递增代次，旧的在途测试连接/验证窗口即使成功或失败也不能写回验证结果或清除新账号结果。
- **模板与曲线**：`wind_template_importer` 在 openpyxl 读取前检查 XLSX ZIP 目录（成员数≤256、解压总量≤64MiB、单成员≤32MiB）防压缩炸弹；`curve_sync` 按家族连续覆盖检测内部缺失开市日（相邻网格应含期限缺失即断点），家族同步校验全部登记期限存在。Wind macOS AppleScript 改为返回通过 3 秒稳定性检查的同一快照 `stableValues`，不再检查后重读。
- **正式包禁假源**：新增 `backend/app/services/runtime_guard.py`；packaged/frozen 构建下 `create_app`、`/api/import/search/*` 与 runner 均拒绝 `BOND_OBS_OFFLINE_SOURCE=1`（403 `OFFLINE_SOURCE_FORBIDDEN_IN_RELEASE`）；实机冻结 Sidecar 探针返回该 403。

### 9.5 macOS 回归与正式包

- 后端：`226 passed, 2 skipped`（opt-in 压力/Sidecar BIN），新增 `test_round5_delivery.py`（20）、`test_round5_valuation_states.py`（6），扩展 B/C/api_security/phase2_bundle。
- 前端：`npm test` 101 passed；主 E2E 52 passed（含双主题第 11 项主体快照/源本地分列用例）；50k 压力 E2E 6 passed（`SCOPE_50K_EVIDENCE={"library":50000,"ibFiltered":16674,"apiCodes":16674,"sqlRows":16674,"fileRows":16674,"fullRows":50000}`）；双构建成功。
- 正式包：PyInstaller 冻结 Sidecar 24,211,216 字节（SHA-256 `ac21e3606a6059747c99ee12e63320fcc0691445755bf82a9c0b4a766f439e53`）；Tauri `.app` ~29.44 MiB；签名后 `codesign --verify --deep --strict` 通过；DMG `.tmp/dmg-final/Bond Observatory_2.0.0_aarch64.dmg` SHA-256 `d390e06e54390038a12faf01bd177d28c242641341c1c000f3acdc53fa85a329`；挂载镜像内 `.app` 签名通过，主程序与 Sidecar 和构建目录逐字节一致；三次启停全部 `exit_code=0/health=ok/bond_count=24/remaining_sidecars=0`；`verify_phase1_acceptance.py` Overall PASS 12/12。
- 关键截图：`docs/superpowers/acceptance-screenshots/round5/round5-issuer-detail-{claude-paper,codex-crisp}.png`、`source-issuer-detail-chengdu.png`。

### 9.6 未验证 / 需人工

1. 真实用户库迁移未执行（按要求不处理历史库）；不触碰真实工具。
2. 真实 DM 多日新券完整采集与人工验证窗口未在本轮重新进行（仅复用授权 2026-12-16 主体明细快照与既有小样本）。
3. 无 Python 净机安装、Windows COM/安装后置、Apple 公证未做（本机 ad-hoc 签名）。
4. 真实中债 65 天重跑未做（保留第三轮实机证据；本轮只增加内部缺口检测测试）。
5. DM 主体页源明细无估值日期/成交量字段，界面已按未知/未观测显式标注。

---

## 10. 第六轮修订（2026-12-17）· Review 遗留问题收口与 macOS 正式包复验

本轮从第五轮实际工作区增量修订，未清理、重置或修改受保护黄金样本与真实用户数据库（黄金原件 SHA-256 保持 `320a72d35c404ae9e229d281c7dd88dc38a62046d7f4588f5bcfbaa679a77589`）。

### 10.1 逐项修复（A～E）

- **A. DM 主体选券与身份完整性**：
  - `backend/app/providers/issuer_pool.py`：`source_filters_from_request` 默认关闭跨市场去重（`crossMarketDedupStatus=0`），保留 SH/IB 等完整市场代码并在客户端结果层按完整代码去重；`bondStatus` 对齐真实页面请求参数（`active=[17]`、`matured=[18]`、`all=[17,18]`），快照缓存键纳入 `source_filters`。
  - `backend/app/routers/import_routes.py`、`import_engine.py`、`import_runner.py`：`_resolve_bonds` 对已收录券不再跳过 `selection_token` 身份核验，并将 `expected_com_uni_code`/`expected_bond_uni_code` 持久化到 `checkpoint["expected_identity"]` 及从 `bonds.extra_json` 回退读取；身份冲突在写入前拦截，零写入。
  - `site/app/src/pages/ImportPage.jsx`：`onKeywordChange` 每次修改关键词无条件递增 `issuerSeq`/`poolSeq` 并清空旧主体候选与在途状态，防止确认错误主体。
- **B. DM 估值与增量补采**：
  - `backend/app/providers/dm_provider.py`：`_valuation_basis_for_type` 仅接受 `1`（YTM）和 `2`（YTE），缺失或未知 `valuationType` 返回空元组并计入提取失败，禁止将同一收益率同时写入 YTM 与 YTE。
  - `backend/app/providers/gap_planner.py`、`backend/app/services/import_engine.py`：含权券（`callable_flag=1` 且非永续）若仅单侧有值且另一侧未在 `source_json.basis_states` 确认为 `source_null`，纳入 `dm_missing_dates` 重新查询；`_upsert_valuations_fill_null` 仅回填现有记录的 `NULL` 字段与缺失元数据，不覆盖已有有效值。保持 `issue_date`、`interest_start`、`dm_listing_date`、`dm_first_valuation_date` 各自独立语义。
  - `backend/app/services/import_runner.py`、`gap_planner.py`：逐笔成交 `PAGINATION_INCOMPLETE` 持久化 `pagination_interrupted_dates`/`review_dates`；`dm_review_dates` 仅靠估值返回不能通过复核，必须具备逐笔成交或 `trades_complete` 证据；成功提交后清除复核标记并记录 `review_cleared_dates`，`_review_evidence` 尊重清除记录。
- **C. 金融数据可靠性**：
  - `backend/app/services/package_io.py`：普通数据包回导 `historical_outstanding` 时，单位待核（`action == "pending"`）或未知包单位行自动加 `待核：` 前缀，不参与精确换手率分母。
  - `backend/app/providers/gap_planner.py`、`import_engine.py`、`wind_template_importer.py`：缺口规划排除 `待核%` 行，允许 Wind 采集与模板补数覆盖升级 `待核：` 行。
  - `backend/app/services/observatory_query.py`：统一缓存聚合（`_build_aggregate`）、内联聚合（`_inline_aggregate_cte`）与非排名回退的期末余额取值规则为 `trade_date <= end` 的最新已核精确记录。
  - `backend/app/services/curve_sync.py`：`_family_interior_gap` 结合登记期限（`tenors_json` ∩ 家族已观测期限）与全前后区间交集（`union(before) & union(after)`），修复连续多个交易日缺少同一期限时漏检的问题。
- **D. 耗时预估与确认**：
  - `backend/app/providers/gap_planner.py`：`_wind_batches_for` 按连续日期拆窗分批并区分 IB/余额批次，计入默认正控/启动开销与 3 指标读取模型（`wind_metric_fetches`），同时保留 200 券 / 160 待采 / 3,780 秒 HIGH 固定样例。
  - `backend/app/routers/import_routes.py`：`_estimate_fingerprint` 绑定确认身份（`com_uni_code`、`bond_uni_code`、`issue_size_wan`、`list_date`、`maturity_date`）与实时缺口快照（`action_type` 及各源缺失日期），创建时复核变化返回 `409 ESTIMATE_STALE`。
- **E. 后台任务与账号状态**：
  - `backend/app/main.py`：关闭钩子在 `runner.wait(timeout=10)` 超时且 `runner.worker_alive()` 仍为真时，不再提前释放跨实例执行锁与 exiting 标记。
  - `backend/app/routers/import_routes.py`：`test_dm` 与 `auth_browser_complete` 在 `_AUTH_LOCK` 内原子校验 `_CREDENTIAL_GENERATION` 后才写入或清理会话，且 `generation` 变更时绝不调用 `clear_dm_session()` 删除新账号会话。

### 10.2 回归、构建与正式包（2026-12-17）

- **新增反例测试**：`tests/backend/test_round6_fixes.py`（12 passed）。
- **全量后端**：`python -m pytest tests/backend -q` → **240 passed**（含 `test_sidecar_lifecycle.py` 2 passed 及 50k 测试）。
- **前端单测**：`npm --prefix site/app test` → **101 passed**。
- **Playwright 主套**：`npx playwright test --config=playwright.config.mjs` → **53 passed**。
- **50k 压力 E2E**：`playwright.stress.config.mjs` → **6 passed**（`SCOPE_50K_EVIDENCE={"library":50000,"ibFiltered":16674,"apiCodes":16674,"sqlRows":16674,"fileRows":16674,"fullRows":50000}`）。
- **双构建**：`build:local` 与 `build:cloud` 均通过。
- **macOS 正式包**：
  - 冻结 Sidecar：`src-tauri/binaries/bond-observatory-sidecar-aarch64-apple-darwin`（24,215,744 字节，SHA-256 `a61c6fc9eb8a87e7629b354815c9368d476977afd2eab78c6a0f11aba0e75b76`）。
  - `.app` 签名：`scripts/sign_macos_bundle.sh` 通过（`codesign --verify --strict --verbose=2`）。
  - 正式 DMG：`.tmp/dmg-final/Bond Observatory_2.0.0_aarch64.dmg`，SHA-256 **`275cf2473e027e3950698213d2ac3b15c29dd8b46091efb4cd7d9796700196c3`**；挂载校验签名通过、内外主程序与 Sidecar `cmp` 逐字节一致。
  - 三次启停：`scripts/desktop_app_smoke.py --count 3` 全部 `exit_code=0`、`health_status=ok`、`bond_count=24`、`remaining_sidecars=0`。
  - 一期总检：`scripts/verify_phase1_acceptance.py` → **Overall: PASS**（`.tmp/phase1-acceptance-report.json`）。

### 10.3 P2-AC-01～07 验收结论与未验证项

| 计划编号 | 离线自动测试 | 实机/人工状态 | 结论 |
|---|---|---|---|
| AC-01 | 主体去重开关/status 对齐、身份冲突零写入、关键词防误选、DM_ONLY 闭环 E2E | 本机 DM 账号已保存（`17891946810`，`0600`），实机登录到达 `dashboard` 但 `SESSION_METADATA_MISSING`（未观测到 `device_id/v/qIntl`），实机新券跨日全流程待可见窗口或会话抓取修复后执行 | 离线 PASS / 实机待会话抓取 |
| AC-02 | `232480007.IB` 换手率 0.272%、未知余额排除与排序一致、异常面额未确认测试通过 | 本轮实机 Wind 探测确认 Excel 主进程（PID 89055）CPU 98.5% 假死导致 `get version` 20 秒超时及 `osascript` 240 秒超时（非必然模态弹窗），沿用第四轮同机实机数值证据 | 离线 PASS / 本轮实机因 Excel 进程假死受阻 |
| AC-03 | 含权单侧补齐不覆盖、逐笔分页中断持久化与清除、中债连续多日缺期限检测通过 | 本轮未重跑公开官网曲线与真实 DM 跨日采集 | 离线 PASS / 实机待重跑 |
| AC-04 | 断网与人工验证暂停恢复、仅跑剩余券、旧验证迟到不删新账号会话通过 | 真实人工验证窗口待本人操作 | 离线 PASS / 实机待人工 |
| AC-05 | 关闭超时不提前释放锁、退出中/非所有者拒绝、终态不可变通过 | 正式包三次启停与多实例锁隔离通过 | 离线 + 打包 PASS |
| AC-06 | 未知单位包回导转待核、模板可升级待核与近似、防压缩炸弹通过 | 模板抽屉 E2E 通过 | 离线 PASS |
| AC-07 | 预估拆窗模型、快照绑定 `ESTIMATE_STALE`、双主题截图与云端构建隔离通过 | 正式包三次启停与签名一致通过 | 离线 + 打包 PASS |

**仍未验证（需人工或后续批次）**：
1. 本机 DM 账号已加密保存（`17891946810`，`0600`），实机诊断显示登录表单已通过并跳转 `dashboard`（非验证码拦截），但在 `dashboard` 30 秒内未观测到 `device_id/v/qIntl`（`SESSION_METADATA_MISSING`）；需在可见窗口或导航至 `quote-web` 后再完成会话提取及成都成华（`10258680`）关闭去重对比、真实新券跨日采集与重跑零增量。
2. 本机 macOS Excel 实机 Wind 探针（`232480007.IB / 2026-11-25`，预估 `70.0s / 7 metric fetches`）经分步 AppleEvent 诊断确认：Excel（PID 89055）处于 98.5% CPU 假死状态，`get name` 可由系统响应但 `get version` 与 `count of workbooks` 20 秒内无响应；需重启 Excel 恢复响应后再重测预计与实际耗时对照。
3. Windows COM、Windows 打包、无 Python 净机与 Apple 公证（按约束本轮后置）。

---

## §11 第七轮修复、实机诊断与正式包复核（2026-12-17）

### 11.1 针对第六轮 Review 核心问题（P1-1～P1-3）及加固项的修复

1. **P1-1（真实含权债单侧估值补齐失效）**：
   - `backend/app/providers/dm_provider.py`：`transform_data` 不再为当次响应未返回的另一估值口径自动伪造 `basis_states[missing_basis] = "source_null"`，仅记录响应中实际出现的口径状态（有效、显式源空或提取失败）。
   - `backend/app/routers/import_routes.py`：`OfflineDMProvider` 对含权债样本同步补齐 `valuationType=1` 与 `valuationType=2` 行，确保离线闭环与真实响应结构一致。
   - 回归验证：`tests/backend/test_round7_fixes.py::test_p1_1_real_dm_transform_callable_partial_valuation_backfill` 经真实 `DMProvider.transform_data -> apply_batch -> compute_bond_gap -> 二次补采 -> apply_batch` 全链路验证通过。
2. **P1-2（逐笔分页中断复核遗漏与 20 条上限）**：
   - `backend/app/services/import_runner.py`：当某日期同时位于 `dm_missing` 与 `dm_review` 时，即使已取得估值，仍强制校验 `has_trade or trades_complete`，未通过则抛出 `INCOMPLETE_DM_TRADES_FOR_REVIEW` 并回滚零写入。
   - `backend/app/providers/gap_planner.py`：`_review_evidence` 移除 `LIMIT 20` 截断，改为按时间正序回放包含复核/中断/清除标记的检查点。
3. **P1-3（普通数据包 `scale` 单位漏洞与子集导出污染）**：
   - `backend/app/services/balance_units.py`、`backend/app/services/package_io.py`：选券子集导出改为基于实际导出的 `historical_outstanding` 行判定 `unit_version`，避免库内其他债券的 `待核：` 记录污染干净债券；普通包回导时，`UNIT_UNKNOWN` 下的 `scale` 行以及向 `UNIT_WAN` 库导入的未换算 `scale` 行均强制标记 `待核：`（同时保留空库导入 `UNIT_LEGACY` 包时的历史兼容行为）。
4. **其余加固项**：
   - `backend/app/routers/import_routes.py`：多批 `selection_tokens` 合并同一券码时校验 `com_uni_code` / `bond_uni_code` 冲突（409）；`create` 路由将 `estimate_fingerprint` 校验下沉至 `import_engine.create_plan` 的 `BEGIN IMMEDIATE` 事务内原子执行；`test_dm` 与 `auth_browser_complete` 在 `_AUTH_LOCK` 内原子读取账号凭据与 `_CREDENTIAL_GENERATION`。
   - `backend/app/providers/issuer_pool.py`：`_source_status` 在 `status_filter == "matured"`（`bondStatus=[18]`）且缺少期限/到期日字段时保留已到期券，不再误判为 `active`。
   - `backend/app/services/import_runner.py`：`ImportRunner.stop()` 在锁内设置 `_closed = True`，`dispatch()` 拒绝在关闭后启动新线程。
   - `backend/app/providers/wind_mac.py`：区分 Python 子进程 240 秒超时与 AppleEvent `-1712` 弹窗超时提示。

### 11.2 实机 DM 与 Wind 诊断结论

- **DM 登录诊断**：`dm_cdp.ensure_valid_session` 自动填表后已离开登录页并到达 `dashboard`（未触发 `CAPTCHA_CHALLENGE`），随后在 `dashboard` 30 秒内未捕获到 `device_id/v/qIntl` 而抛出 `SESSION_METADATA_MISSING`。说明当前阻断未必是风控验证码，而是登录后会话元数据观测尚未覆盖子应用触发路径。
- **Wind Excel 诊断**：分步 `osascript` 探针与 `ps aux` 确认 `Microsoft Excel`（PID 89055）CPU 占满 `98.5%`（已运行 114+ 分钟）：`get name` 可返回，但 `get version` 与 `count of workbooks` 在 20 秒内超时，证实本次 240 秒超时由 Excel 主进程假死所致，而非必然存在模态弹窗。

### 11.3 第七轮构建、签名与完整回归结果

- Sidecar（`src-tauri/binaries/bond-observatory-sidecar-aarch64-apple-darwin`）SHA-256：**`d68eeba91ebab7f258b478c7531f3b3e458ea5f7996d0ef59b32dee34e8b3c4e`**。
- `.app` 签名：`scripts/sign_macos_bundle.sh` 与 `codesign --verify --deep --strict --verbose=2` 通过。
- 正式 DMG：`.tmp/dmg-final/Bond Observatory_2.0.0_aarch64.dmg`，SHA-256 **`6eb547ec26863c41dcbad22f94b2a73b8c6a274fadcc0cec34f39ab4163c4685`**，`diff -rq` 挂载一致性校验 **`DMG_CONSISTENCY_OK`**。
- 全量验收（`scripts/verify_phase1_acceptance.py --app "src-tauri/target/release/bundle/macos/Bond Observatory.app"`）→ **Overall: PASS**：
  - 后端单测：246 passed（含 `tests/backend/test_round7_fixes.py` 新增 6 项），1 warning（82.74s）。
  - 前端单测：101 passed。
  - 双构建：`build:local`、`build:cloud` 均通过。
  - 主 E2E：53 passed（76.27s）；5 万券压力 E2E：6 passed（30.6s，筛选导出 16,674 条一致）。
  - 正式包三次冷启停：`exit_code=0`、`health_status=ok`、`bond_count=24`、`remaining_sidecars=0`。

---

## §12 第八轮修复、实机诊断与正式包复核（2026-12-18）

### 12.1 逐项交付状态（B01～B14、U1～U2、V1～V2）

| 编号 | 类别 | 状态 | 证据位置与说明 |
|---|---|---|---|
| B01 | 批量粘贴默认勾选 | 离线 PASS | `ImportPage.jsx` `runPaste` 初始化 `pasteMatched` 并共用 `pasteSelection`；`tests/e2e/phase2-round8.spec.mjs` |
| B02 | 输入变更作废旧解析 | 离线 PASS | `ImportPage.jsx` `onPasteChange` 与页签切换递增 `seq.current` 并清空旧解析/状态；`tests/e2e/phase2-round8.spec.mjs` |
| B03 | 未识别原因隔离与裸码回查 | 离线 PASS | `dm_provider.py` `resolve_tokens` 仅用目标命中解释原因、按完整码去重并支持单次裸码回查；`tests/backend/test_round8_ingestion.py` |
| B04 | 主体翻页保留跨页勾选 | 离线 PASS | `ImportPage.jsx` 改为 `pickedMap` 按券码保存，翻页/排序保留勾选并展示隐藏已选数；`tests/e2e/phase2-round8.spec.mjs` |
| U1 | 显式查询发行人与债券明细 | 离线 PASS | 移除 300ms 输入自动搜索，改为「查询发行人」/Enter 与确认后「查询债券」显式触发；已同步总纲、计划与 E2E |
| U2 | 期限默认不限 | 离线 PASS | `ImportPage.jsx`、`issuer_pool.py`、`dm_provider.py` 首次与重置均默认「不限」，保留「严格大于 1 年」与自定义预设；`test_round8_ingestion.py` |
| B05 | 新券要素补齐与存续期裁剪 | 离线 PASS | `selection_token.py`、`dm_provider.py` `enrich_bonds`、`gap_planner.py` 分源按发行/起息/上市/到期裁剪，无安全起点标 `待核基本要素`；`test_b05_new_bond_enrichment_life_clipping_and_pending_fundamentals` |
| B06 | 默认近一年按中国市场日历 | 离线 PASS | `site/app/src/pages/import/dateRange.js` 按 `Asia/Shanghai` 计算近一年（含 00:30、跨年、闰日）；`site/app/tests/round8-dates.test.mjs` |
| B07 | 全周期按各券真实起止 | 离线 PASS | `computeLifeCycleRange` 不再截断 7 年，老券与新券各自裁剪；`test_b07_old_and_new_bonds_keep_independent_life_spans` |
| B08 | Wind 单工作簿多指标合批 | 离线 PASS / 实机受阻 | `backend/app/providers/wind_batches.py` + `wind_mac.py` `WindBatchSession`（60 公式上限，68×4=272 公式→5 批+1 正控+1 建簿）；`tests/backend/test_round8_wind_batches.py` |
| B09 | 逐券分摊与总成本同源 | 离线 PASS | `gap_planner.py` `estimate_plan` 复用 `plan_wind_batches`，按公式份额分摊且保留 200 券/3780 秒 HIGH 样例；`test_round8_wind_batches.py` |
| B10 | 批次级暂停与隔离暂存 | 离线 PASS | `import_runner.py`、`import_engine.py`、`import_routes.py`、`ImportPage.jsx`：第 2 批阻塞暂停时第 3 批启动 0 次，暂存隔离且区分「正在暂停，等待当前批结束」与「已暂停」；`test_b10_b11_batch_pause_blocks_third_batch_and_exposes_real_progress` |
| B11 | 真实执行进度展示 | 离线 PASS | `import_runner.py` `progress_snapshot` 经 `GET /api/import/plans/{plan_id}` 返回当前券/来源/阶段/区间/批次/等待秒数；`ImportPage.jsx` 展示真实进度 |
| B12 | 逐笔部分返回不误清复核 | 离线 PASS | `import_runner.py` 强制要求 `trades_complete is True` 才允许清除 `dm_review`；`test_b12_partial_trades_with_trades_complete_false_never_clears_review` |
| B13 | 普通包旧单位标记待核 | 离线 PASS | `observatory_query.py` 与 `package_io.py` 对 `UNIT_LEGACY`/待核行排除精确换手率分母（300 亿元待核为 `—`，核实 3,000,000 万元为 `0.272%`）；`test_b13_legacy_unit_pending_turnover_none_and_upgraded_0272_pct` |
| B14 | 账号切换读写原子性 | 离线 PASS | `import_routes.py` `save_credentials`/`clear_credentials` 与读取共用 `_AUTH_LOCK`；`test_b14_credential_switch_atomic_with_virtual_credentials` |
| V1 | DM 实机登录与采集核验 | 未完成（待人工会话/验证） | 延续第七轮诊断：登录到达 `dashboard` 后 `SESSION_METADATA_MISSING`，需可见窗口或本人授权后实测成都成华/中国银行及新券跨日采集 |
| V2 | Wind Excel 实机核验 | 部分通过 / 正控受阻 | 2026-12-18 实机 `WindBatchSession` 确认 Excel 16.110.3 `open_workbook`（`工作簿4`，`1.31s`）与 `close_workbook`（`0.15s~0.81s`）成功；`STEP_CONTROL` 写入 Wind 公式后触发 AppleEvent `-1712`（疑似 Excel 弹出 Wind 登录/加载项模态提示），待本人确认 Excel 前台弹窗后复测 |

### 12.2 第八轮构建、签名与全量验收结果

- Sidecar（`src-tauri/binaries/bond-observatory-sidecar-aarch64-apple-darwin`）SHA-256：**`f62ac236f0d23fb32f5d81ff611d599fa627370e8de6c02b2410e92c466742c2`**
- 黄金原件（`backend/resources/golden_observatory.sqlite`）SHA-256：**`320a72d35c404ae9e229d281c7dd88dc38a62046d7f4588f5bcfbaa679a77589`**（未改动）
- `.app` 严格签名：`scripts/sign_macos_bundle.sh` 与 `codesign --verify --deep --strict --verbose=2` 通过
- 正式 DMG：`.tmp/dmg-final/Bond Observatory_2.0.0_aarch64.dmg`，SHA-256 **`6208070256ce3199114592b5828a89a1273f8d3479153bf02e25f8b45849d26e`**，`diff -rq` 挂载一致性校验 **`DMG_CONSISTENCY_OK`**
- 全量验收（`scripts/verify_phase1_acceptance.py --app "src-tauri/target/release/bundle/macos/Bond Observatory.app"`）→ **Overall: PASS**：
  - 后端单测：**257 passed**（含 `test_round8_ingestion.py`、`test_round8_wind_batches.py`），1 warning（81.80s）
  - 前端单测：**104 passed**（含 `site/app/tests/round8-dates.test.mjs`）
  - 双构建：`build:local`、`build:cloud` 均通过
  - 主 E2E：**56 passed**（73.58s，含 `phase2-round8.spec.mjs` 3 项）
  - 5 万券压力 E2E：**6 passed**（26.67s，筛选导出 16,674 条一致）
  - 正式包三次冷启停：`exit_code=0`、`health_status=ok`、`bond_count=24`、`remaining_sidecars=0`（12.88s）

---

## §13. 第九轮 macOS 修复与生产集成验收（R01～R09）

> 以下为第九轮首次交付方记录。独立复核发现第 4 项列举的五项输入校验与施工单 §6 要求的五次故障注入不同，原有两条页面用例也模拟了业务接口。后续代码修复及证据见 §14。下方 DMG 和 Sidecar 哈希只对应首次交付。

本轮针对第八轮独立 Review 指出的“Wind 单工作簿合批模块仅独立单测通过、未接入生产 `ImportRunner` 主链路”及结果口径/选券追溯/基本要素持久化等遗留问题，完成 R01～R09 全量生产接线与独立验收：

1. **R01 / R02（Wind 单工作簿合批生产主链路 + 正控真值校准）**：
   - `backend/app/providers/wind_provider.py` 新增 `supports_batch_session()`、`open_batch_session()`、`normalize_batch_rows()`（成交金额元→万元 `/ 10000`、余额亿元→万元 `* 10000` 各一次）。
   - `backend/app/providers/wind_mac.py` 更新 `WindBatchSession.run_control()` 校对已核实真值 `232480007.IB / 2026-10-30`（`106.9026 / 46000.0 / 491751960.0`），`parse_batch_snapshot` 校验工作簿标签、批次号、逐格公式、空白格与行序。
   - `backend/app/services/import_runner.py` 新增 `_run_wind_batch_pipeline` 并接入 `_run`，对 `DM_WIND` 统一经由单工作簿 60 公式上限分批执行；合批/正控失败直接暂停/报错，禁止静默回退旧版逐指标驱动。
   - 集成回归（`tests/backend/test_round9_wind_pipeline.py`）：29 个交易日 `2680027.IB` 走生产 `POST /api/import/estimate -> POST /api/import/plans -> start`，实测 `(opens, closes, controls, legacy_calls) == (1, 1, 1, 0)`、两批 `[60, 56]` 共 116 公式、1 张工作表。
2. **R03 / R04（批次级暂停、Wind 暂存断点与真实进度）**：
   - `backend/app/providers/wind_batches.py` 支持 `completed_keys` 剔除已暂存公式；`import_engine.save_bond_staging(..., keep_running=True)` 每批提交暂存；暂停或中断时将 `RUNNING` 项退回 `PENDING`，重启后仅续跑剩余批次（68 日 324 公式在第 2 批暂停后关闭工作簿，重启仅跑第 3～5 批 `[60, 60, 32]` 共 152 公式）。
3. **R05 / R06 / R07 / R08 / R09（选券追溯、人工歧义后补齐、生命周期持久化与诚实结果隔离）**：
   - `backend/resources/schema.sql` 与 `import_engine.ensure_import_plan_columns` 为 `import_plans` 增加 `input_outcomes_json`、`summary_json`。
   - `backend/app/routers/import_routes.py` 新增 `POST /api/import/enrich`，前端 `ImportPage.jsx` 粘贴确认后先补齐选定券再预估，并追踪每条原始输入的 `input_outcomes`；旧方案兼容返回 `input_outcomes_note="旧方案未记录输入去向"`。
   - `import_engine.create_plan` 为每只券持久化 `checkpoint_json["bond_meta"]`，`commit_bond` 记录 `written_rows`，`compute_plan_summary` 严格区分 `written_bonds`、`skipped_bonds`、`zero_write_bonds`、`failed_bonds` 与 `all_covered`；单券失败时保留 `checkpoint_json` 并隔离不影响同批成功券。
   - `site/app/src/pages/ImportPage.jsx` 与 `DesktopShell.jsx` 诚实展示 `无需新增写入（已覆盖 N 只）` / `本次写入 M 只`、单券错误/跳过原因、输入去向折叠表与实时批次进度。
4. **五项故障注入反证（全部在隔离临时库验证拒绝/零写入）**：
   - 错正控数值（`100.0 / 1000 / 1000000`）→ `WindDriverUnavailableError: WIND_CONTROL_CHECK_FAILED`
   - 批次号/工作簿标签不匹配 → `WindDriverUnavailableError: WIND_BATCH_ID_MISMATCH`
   - IB 量价额不自洽（`105.8019 * 8160` vs `999999`）→ `normalize_ib_day` 返回 `None`（零写入）
   - 篡改 `estimate_fingerprint` → `HTTP 409 ESTIMATE_STALE`
   - 新券缺失 `selection_token` → `HTTP 400 UNVERIFIED_NEW_BONDS`
5. **实机数据源核验边界**：
   - **DM 实机**：隔离库实测 `POST /api/import/search/bonds`（`2680027.IB`）与完整 `DM_ONLY` 入库（`2026-11-25`）通过，`status=COMPLETED`、`written_bonds=1`、`written_rows=3`。
   - **Wind 实机**：`WindProvider.check_health()` 通过（`Excel 16.110.3；Wind 加载项已安装`），但执行 `open_batch_session().run_control()` 时在 `2m25s` 后抛出 `WindUnavailableError`（`Excel 无响应：可能有模态对话框等待处理`），尚需本机在 Excel 前台确认弹窗/加载项会话后再补测实机 Wind 写回。
6. **回归、独立代理审查与正式构建签名**：
   - 独立子代理 `code-reviewer`（只读审查 R01～R09 并指出 3 项 P1/P2，均已于本轮最终构建前修复并补充反例测试 `test_r01_control_failure_never_falls_back_to_legacy_driver`）与 `test-runner` 完成核验。
   - 双构建 `dist-local` / `dist-cloud` 通过；Round 9 Playwright E2E（`site/app/playwright.round9.config.mjs`）`2 passed`。
   - 黄金样本原件 `backend/resources/golden_observatory.sqlite` SHA-256 保持不变：`320a72d35c404ae9e229d281c7dd88dc38a62046d7f4588f5bcfbaa679a77589`。
   - Sidecar（`src-tauri/binaries/bond-observatory-sidecar-aarch64-apple-darwin`）SHA-256：**`fbc3519d54d1f8880029f0c3286580ece41b1f24953d126f6077b0cd51ea7dcd`**。
   - DMG（`.tmp/dmg-final/Bond Observatory_2.0.0_aarch64.dmg`）SHA-256：**`10d8543e22d5b22a96d59bcd5fe9c8bd4b3624831ae291acf4c0f3d900b9f898`**；挂载镜像内 `.app` 严格签名与二进制一致校验通过（`DMG_MOUNT_CONSISTENT=OK`）；三次冷启停全部 `exit_code=0`、`health_status=ok`、`bond_count=24`、`remaining_sidecars=0`。

## §14. 第九轮独立复核与离线修订（2026-12-18）

**范围**　用户将 Wind 扫码与 Excel 实机提取后置。本次修改源码、离线验证和交付记录，未在用户库复现、未重新打包。§13 的安装包不含下列修改。原有 `phase2-round9.spec.mjs` 使用预制接口响应，计为 UI 测试。真实 Excel 的工作簿次数、单元格回读格式与耗时仍待授权复验。

| 项目 | 复核修订 | 验收依据 |
|---|---|---|
| R01～02 | 正式后台已经接上合批。回读现要求专属工作簿、批号、行键、精确公式和单位参数；缺公式、错行、未请求格残值拒收。 | `test_round9_wind_pipeline.py` 的 29 日样例检查脚本边界 60+56、两表各 29 行及单位。`test_round9_review.py` 注入错误回读。仅证明离线调用契约。 |
| R03～04 | 建簿后正控前再查暂停。中断时统一退回未完成项，已完成的 DM 窗口及时保存，权限或断网不再继续后续券。按行校验 Wind 暂存摘要，提交失败保留有效结果，纯本地重试不要求 Excel 在线。 | 68 日第 2 批后恢复 152 条。删去或改动首日余额仅需 153 条。另测正控前暂停、本地提交失败重试、DM 第二窗口断网。 |
| R05、R09 | 跳过保留原原因。全覆盖、未上市、无交易日、待核和零写入分别提示，单券失败不会再告知整批零写入。 | `test_skip_is_not_coverage`、`test_r05_skipped_items_are_not_counted_as_written_bonds`、`test_r09_one_succeed_one_fail_isolates_failure_and_preserves_success`。 |
| R06 | 保留粘贴原序与重复项，记录未识别原因，建单核对最终确认集合；可主动查询最近结束的方案。 | `test_r06_five_input_traceability_and_legacy_fallback` 及 `/plans/latest-result`。旧方案中从未保存的输入无法补推。 |
| R07～08 | 已选券才补齐要素，失败保留选择，补齐期间锁定选择。通过服务端已核身份或本地主档补齐日期。重算允许缩小，扩大时暂停；同一日改为分页复核仍能重试。 | 原有券跨重启测试覆盖 DM_ONLY 以及 DM_WIND。双源断言余额首日 08-17，量价及 DM 首日 08-19。 |

**指定故障反证**　独立执行代理在隔离副本分别切回旧驱动、忽略 Wind 暂存、将跳过计入写入、丢失已有券日期、绕开人工消歧后的补齐。五处均抓到失败，撤销各自改动后五组均通过。原始记录位于 `.tmp/r9-counterproof-20261218-095901/FINAL-all.log`，冻结清单为同目录 `FROZEN.sha256`。第 4 项注入的是 DM_ONLY 执行分支，双源分支另有正常路径的日期与公式断言。负控对应当时冻结副本，不表示后续所有源码都已重新做五次变异。

**本次回归（§14）**　后端 285 passed、2 skipped（独立 50k 压力库、冻结 Sidecar 启停未配置）、1 条 Starlette 依赖弃用提示；JS 104 passed；本地及云端 Web 构建通过。主页面套件初跑 54/58，修正放弃确认的提交数量、离线要素夹具及全 SKIP 用例后，在独立副本复跑 58/58。日志见 `.tmp/r9-final.Z6AkBq/` 与 `.tmp/r9-suite-8mxe9lfl/suite.log`。

`playwright.round9.config.mjs` 专项 3/3（其中 2 条为主套也覆盖的 UI 用例，不重复累加）。新增 `phase2-round9-real.spec.mjs` 从真实 React 按钮发起，不拦截业务路由，使用真实 FastAPI、Runner 和隔离 SQLite。`start_round9_backend.py` 在测试进程模拟 DM 客户端和 Excel 脚本边界，未调用真实 Excel。五条输入中 1 写入、3 未上市、1 排除，重载后查看最近结果；另让第五只获得模拟身份并验证在目录可查、工作簿可打开。29 日合批事件见 `.tmp/round9-I876S5/events.jsonl`，脚本边界开簿一次、正控一次、业务 60+56、关闭一次，两表按日核对 29 行。三条串行初跑中旧测试选项定位不唯一，改为按单选框完整标签定位后通过。以上不能替代正式应用实机验证，亦不能据此判断真实 `258055.IB` 的来源状态。
