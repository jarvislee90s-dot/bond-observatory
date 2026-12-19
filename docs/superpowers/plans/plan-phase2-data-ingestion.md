# Bond Observatory 阶段二施工清单 · 本机 DM 与 Wind 采集、续传和补数

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal**　投研人员在桌面端确认名单、预估工作量、执行可续传采集，随后在工作簿与分析看板核对结果。

**Architecture**　桌面适配器负责请求，FastAPI 统一鉴权并协调单活方案。Provider 只读取和转换，导入引擎按券提交 SQLite 事务，提交后通知已打开的页面刷新。

**Tech Stack**　React 19、Vite、Tauri v2、Python 3.11+、FastAPI、SQLite v2、PyInstaller、pytest、Node test、Playwright。

**Spec**　[总纲 v2.3](../specs/2026-12-06-local-cloud-architecture-design.md) 定义 G3、R2.3、R5.1～R5.2 与阶段边界。[UI 专项 §2～5](../specs/2026-12-13-bond-workbook-and-ui-design.md) 定义共用操作、固定区域、控件和双皮肤。[导入线稿](../specs/2026-12-06-ui-wireframe-v3.html#page-import) 给出布局示例。本文维护工程接入、测试和验收，示例数据与按钮不改变上游约束。

## Global Constraints

| 从哪里进入 | 用户确认什么 | 允许的写入 |
|---|---|---|
| 数据集浏览器 → 导入 / 导出数据包 | `.xlsx` 或 `.sqlite` 预检后确认有效数据 | 沿用一期 `/api/packages/*`，允许符合条件的新券，已有同键不覆盖 |
| 数据导入 → 四步采集 | 明确应用名单、配置周期和通道、查看预估、确认执行 | 仅创建方案后启动采集，可新增券并逐券提交 |
| 数据导入 → Wind 缺口模板补数 | `.xlsx` 或 `.csv` 预检后确认 | 只补已有券的两张表，有陌生券整包拦截 |

工作簿「应用选择」只读。官网曲线更新单独触发，云端日历与曲线同步、管理员入口和发布归三期。所有离线测试用黄金库副本、临时 `BOND_OBS_DATA_DIR` 与假数据源。实机仅用获授权账号，人工处理验证，证据、仓库、日志均不含密码、令牌或会话。下列命令默认从实施工作树根目录运行，先激活虚拟环境。提交命令供获得提交授权后按任务使用。

## 当前执行入口 · 第九轮

按[第九轮 macOS 修复任务书](2026-12-18-phase2-macos-round9.md)执行。保留[第八轮](2026-12-18-phase2-macos-round8.md)的显式查询、期限默认不限、要素先行等口径。本轮按正式入口实际调用、逐券写入与独立复核验收 Wind 同表合批、按批暂停和五券去向。旧工作库不迁移、不清理。

## 0. 二期剩余工作执行计划 · 2026-12-16

**交接基线**　主工作区 `main@eb8f8d0` 加实际未提交成果，见[第三轮交付 §7](../specs/2026-12-15-phase2-remaining-delivery.md#7-第三轮修订2026-12-16-数据正确性与任务可靠性)。下列新增清单优先于历史任务表述。A～F 已完成部分用于回归，禁止按旧文件名重建。所有 Windows 专项实现、COM 联调、打包、实机测试与修复均后置，不影响 Mac 当前批次；保留既有兼容性，禁止标记已验。

### 本轮交付与复验

1. **主体券池（B、2.6.2～3、AC-01）**　修改 `backend/app/providers/dm_provider.py`、`backend/app/routers/import_routes.py`、`site/app/src/adapters/localApiAdapter.js` 和 `site/app/src/pages/ImportPage.jsx`。关键词只联想主体；从候选返回的 `full_name` 和 `com_uni_code` 唯一确认后，按主体读取 DM「流通中债券」的债券明细。扩展现有 `search/bonds` 受理 `{issuer_full_name, com_uni_code}` 或 `{tokens}` 二选一，校验全称、编号、债券归属和总数，逐页取齐再筛选。先验证获授权的数据契约。若只有截断搜索，明确标记未列全并保留粘贴，不能以第一页冒充全量或以默认过滤掩盖截断。切换主体后丢弃旧请求，跨批次去重、按券维护有效确认信息，采集前核对最终券码和主体、债券唯一编号。
2. **区间筛选（B、AC-01、U1/U2 修订）**　按总纲 R3.1 在同一快照上先筛选、后分页。默认仅存续、全市场、剩余期限「不限」、估值不限；另设「严格大于 1 年」与「自定义区间」预设（开启「严格大于 1 年」时恰好 1 年不入选，默认「不限」保留未知期限项）。IB/SZ/SH/BJ 按完整市场码多选，统一搜索、核验、采集的市场范围。保留成交量、成交天数、节点期限、存续状态与覆盖区间。禁止为过滤候选逐券拉完整历史。截图主体为成都成华国资经营投资有限责任公司，原始五行中 `13D+2.00Y` 两只、`120D+2.00Y` 两只、`3.75Y+5.00Y` 一只；默认不限时命中 5 只，开启「严格大于 1 年」+ 行权时命中 1 只，切换到期后命中 5 只。估值区间设为 1.50%～1.60%，`184185.SH` 按行权 1.5844% 入选，切到期 1.8975% 后排除。普通券两种模式均用到期口径。
3. **只读预估（B、2.6.5、AC-01）**　扩展 `gap_planner.py::estimate_plan` 与 `ImportPage.jsx::EstimateStep`。保留 `counts`、`plans` 和各类缺口天数，增加 `estimated_rows`、`estimated_bytes`、`dm_seconds`、`wind_seconds`、`estimated_seconds`、`risk_level` 和估算依据。卡片与逐券列按 UI §5，阈值按 Task 2.4。示例 200 只中 32 全新、108 增量、20 仅 Wind、40 跳过，实际待采 160；DM 18 分钟加 Wind 45 分钟为 63 分钟，触发高风险提醒。移出重算、过期响应丢弃并释放忙碌状态、全跳过不启动。`tests/backend/test_providers_base_and_gap.py` 使用固定吞吐参数核对分项与总数，E2E 验证改日期、移券与风险确认，禁止硬编码样例。
4. **数据可靠性（A/C/D/E）**　`scripts/migrate_balance_units.py` 禁止单靠 `Wind Excel` 标签放大；明确区分历史单位、新版万元、运行副本和包来源，未知隔离，混库验证新旧同标签、重复执行、回滚和换手率。先建立独立证据，再决定有歧义历史记录的处理。`wind_mac.py` 区分缺行和确认空白，`wind_base.py` 与 `wind_template_importer.py` 统一异常判定，超时或正控失败不作无插件降级。校验日历完整性和跨窗口曲线有效节点，按家族补缺。DM 保留无匹配 RAW 口径，核实新券存续期与发行规模。回归包括已知缺口、短响应、无驱动纯补数、模板换文件、账户切换及错误脱敏。
5. **任务与刷新（A/C、AC-04～07）**　先取得工作库独占执行权再恢复，派工冲突回退到可续状态。并发暂停与验证统一回收在途项，区分断网、单券错误、需本人验证和权限不足。导入页可直接完成人工接管后继续；打开、清除与验证成功分别反馈。`DesktopShell.jsx` 持有单一观察器，跨页恢复运行面板，禁止运行中重置新建，放弃须确认。逐券写后失效缓存、刷新相关表和导出范围，保留当前查阅与未应用草稿。测试 5 券完成 2 券中断后只跑剩余 3 券、打开第二实例、暂停撞上验证、切页与终态尾批。

**阅读顺序**　以本节为本轮执行入口。§1～§3 保留原始需求、设计及细化测试参考，文中的「新建」、旧占位组件和拟议文件名不代表当前缺失。实施顺序、实际接口和文件以本节为准，业务约束仍遵循总纲与 §2。§4 为最终验收。未授权时不执行文中 Git 提交命令。

| 批次 | 对应原任务 | 完成后应能现场演示 | 前置 |
|---|---|---|---|
| A | 2.4～2.6 | 草稿可找回，完成后直接新建，凭证可清除 | 现有工作区 |
| B | 2.1、2.2、2.5、2.6 | 从空库经 DM 查到新券，预估、采集、逐表对账 | A |
| C | 2.1、2.4、2.5、2.6 | 后台按缺口执行，切页、暂停、重启、仅重试失败项 | A，和 B 先约定名单契约 |
| D | 2.3、2.4 | 先验 Mac 实际取数及分源补缺，Windows 后验 | C 的分源执行契约，驱动开发可与 B 并行 |
| E | 2.1、2.4～2.6 | 无插件也能用 Wind 模板补数、更新中债曲线 | A 与 C 的写入契约 |
| F | §4 | 在签名后的安装包完成端到端实机核验 | B～E |

### 0.1 保护一期成果并冻结接口

- [ ] 保留单券六表、三张公共表、双栏全选、双主题、原始值、四种导出范围及侧栏刷新。复跑 `tests/backend/test_api_dataset.py::test_mixed_balance_visible_in_directory` 和 `tests/e2e/phase1-final-hardening.spec.mjs`。核对真实 HTTP 的 `mixed/1/1`、同券切表和跨券日期不得串用、设置抽屉静置 4 秒无额外范围请求。
- [ ] 补三条边界用例。`site/app/src/pages/DatasetBrowserPage.jsx` 中同表手动应用新日期要作废更早的全区间请求，迟到成功与错误都不得覆盖。`site/app/src/pages/dataset/PublicReferencePanel.jsx` 按当前公共表调用 `getTableBounds`，用日历外曲线记录验证「全区间」，静态曲线登记无日期。`site/app/src/components/PackageTransferDrawer.jsx` 接收真实数据版本，导入期间保持抽屉打开，成功后切回筛选导出须包含新增券，重读期间禁用旧范围。回归文件为 `tests/e2e/phase1-final-hardening.spec.mjs`、`tests/e2e/phase1-export-scope.spec.mjs`。
- [ ] 修改 `tests/e2e/phase1-stress.spec.mjs`，保留 `bond_codes:null` 全库对照，另对 IB 传真实 `filtered_codes`，比对源库 SQL、接口和下载文件唯一代码集合。上次五万券夹具 IB 为 16,674 只，验收按当次 SQL 取真值。不得用全库下载证明已测试筛选名单。
- [ ] 路由统一在 `backend/app/routers/import_routes.py` 的两个现有 router 上扩展，适配器用 `site/app/src/adapters/localApiAdapter.js` 的 `request`。沿用 `POST /api/import/estimate`、`/api/import/plans`、`GET /api/import/plans/active`、`GET /api/import/plans/{plan_id}` 和已有控制方法。保留 `GET /api/settings/dm`、`POST /api/settings/dm/test`、`POST/DELETE /api/settings/dm/credentials`、`GET /api/settings/wind`。原 §3 中不同命名为早期设计，不另建同义接口。支持老 `bond_codes`，新增身份解析契约见 B。严格校验日期、来源、令牌、通道和总数上限，搜索或导出上限不得挪作采集上限。

### 0.2 A · 先让方案可恢复，设置可用

**文件**　修改 `backend/app/main.py`、`backend/app/services/import_engine.py`、`backend/app/routers/import_routes.py`、`site/app/src/pages/ImportPage.jsx` 与 `SettingsPage.jsx`。在 `tests/backend/test_import_engine.py`、`tests/e2e/phase2-import-wizard.spec.mjs` 补以下反例。

- [ ] 先测试创建后未启动就关闭窗口。保留两步接口，DRAFT 必须能在 active 找到并能启动或放弃。并发创建在 `BEGIN IMMEDIATE` 内先检查同一组开放状态，插入方案和项目后一起提交，另一请求得到 409 和当前 ID。旧版本遗留草稿须可见，禁止无提示删除。终态不能再改为暂停或放弃。

```python
def test_draft_can_be_found_after_interruption(client, auth):
    path = '/api/import/plans'
    payload = dict(bond_codes=['232680045.IB'], date_start='2026-10-21',
                   date_end='2026-10-22', channel_mode='DM_ONLY')
    created = client.post(path, json=payload, headers=auth)
    assert created.is_success
    pid = created.json()['plan_id']
    assert client.get(path + '/active', headers=auth).json()['plan_id'] == pid
    assert client.post(path, json=payload, headers=auth).status_code == 409
    assert client.post(f'{path}/{pid}/abandon', headers=auth).is_success
    assert client.get(path + '/active', headers=auth).json() is None
```

- [ ] 进度面板保留最后一次结果，横幅仅展示开放方案。完成或放弃清空 `active`，点击「开始新方案」能实际提交下一批。放弃前确认剩余数量与已提交数据。启动时读取失败应提供重试，不能按空闲处理。
- [ ] 在 `tests/backend/test_api_security.py` 加入预检测试。合法 Origin 的 `OPTIONS /api/settings/dm/credentials` 带 `Access-Control-Request-Method: DELETE`、`Access-Control-Request-Headers: X-Local-Token` 应为 200；非法来源或实际 DELETE 缺令牌仍拒绝。CORS 仅增加所需方法。设置页真实跨端口清除后刷新摘要。
- [ ] 红绿命令 `python -m pytest tests/backend/test_import_engine.py tests/backend/test_api_security.py -q`。首次应暴露草稿不可见和预检失败。修复后均通过，并将完成后连续建两批写入界面回归。

### 0.3 B · 纯 DM 从空库采集第一只券

**文件**　修改 `backend/app/providers/dm_provider.py`、`dm_credentials.py`、`dm_cdp.py`（均在 providers）、现有导入路由、适配器和 `ImportPage.jsx`。测试放入 `tests/backend/test_dm_only_end_to_end.py`、新增 `tests/backend/test_dm_source_contract.py` 和 `tests/e2e/phase2-import-wizard.spec.mjs`。

- [ ] 先以现有 `workflow/vendor/dm_history_mcp/collector.py`、`valuation.py` 的脱敏原始字段建立夹具。替换外部传输，保留真实 Provider、分页、转换及写库。不要用直接构造标准化结果的假源证明字段正确。`workflow/dm_source.py::exact_bond` 仅提供身份，从获授权来源补齐发行规模及存续期，缺失时保留未知。日期、时间、渠道按 `issueTimeDisplay`、`priceSourceDisplay` 等契约验证，拒绝日期字符串 `None`。同秒多笔跨页去重；相同估值日期的行权和到期收益率按口径合并，保留原始证据。
- [ ] 复用 `workflow/workbook_output.py::exchange_rollups` 的渠道、面额、金额和加权净价规则，抽到无文件副作用的共用函数。原始 `volume=100,300`，价格 `98,102`，金额 `9.8,30.6` 时，断言面额 40 万元、成交金额 40.4 万元、加权净价 101。无合法面额时不捏造金额或均价。
- [ ] 设置连接测试在合法授权后通过最小只读业务查询才报成功，重启后验证保存的会话可用。凭证采用有完整性校验的成熟加密方案，密钥独立保护，权限设置失败停止保存，不回显秘密。验证窗口跨请求保留至用户完成、取消或超时；完成后验证授权再恢复。异常、日志、错误响应按白名单脱敏。离线源只从隔离测试入口注入，正式包不得向用户库写入示例行。
- [ ] 增加 `POST /api/import/search/issuers`、`POST /api/import/search/bonds`。返回重名候选、未识别项及经核实的身份。搜索按用户操作访问 DM，给确认后的新券签发绑定本地会话与名单的短期 `selection_token`。预估和创建接收 `bond_codes` 加可选 `selection_token`，已有券兼容原请求，未验证的新券明确拒绝。预估只读不联网，创建时持久化已核身份，禁止保存源凭证。首笔业务提交同时写主档与有效 DM 数据，失败不能留空壳券。
- [ ] 界面保留本地选券，增加发行人查券和批量粘贴、重名逐项处理及已加入名单。预估展示行数、体量、耗时、风险与每券缺口。移出即重算，输入变化废弃旧结果，空集或全 SKIP 禁止创建。确认绑定同版本名单、周期和通道。实测空业务库保留日历，首次 FULL，第二次同范围无新增，原始字段与表内数据能逐项对账。
- [ ] `python -m pytest tests/backend/test_dm_only_end_to_end.py tests/backend/test_dm_source_contract.py -q`，先复现新券拒绝与单位错误，后验新券、重名、空数据回滚、重跑、清除会话及无 Wind 模式。

### 0.4 C · 让预估、执行和断点使用同一份缺口

**文件**　修改 `backend/app/providers/gap_planner.py`、`backend/app/services/import_engine.py`、`backend/app/routers/import_routes.py`、`backend/app/main.py`、`site/app/src/shell/DesktopShell.jsx`、`site/app/src/pages/ImportPage.jsx` 和本地适配器。新增 `site/app/src/shell/useImportPlan.js`。

- [ ] 在 `tests/backend/test_providers_base_and_gap.py` 验全休市、部分缺日历与完全缺失。缺日历必须列市场与缺段，禁止自动按工作日写入。规划时保留估值与逐笔复核依据。执行前、重启时重算未提交项，保留 `checkpoint_json` 中各源切片与已完成边界。
- [ ] 在 `tests/backend/test_import_engine.py` 用记录调用的替身验证分派。不能只验证重复写入为 0，还要验证没有请求已完整日期。

```python
def source_days(plan):
    dm = set(plan.dm_missing_dates) | set(plan.dm_review_dates)
    if plan.action_type in {'WIND_GAP_ONLY', 'SKIP'}:
        dm.clear()
    return sorted(dm), sorted(plan.wind_ib_missing_dates), sorted(plan.wind_out_missing_dates)
```

- [ ] 只有非空切片才调用对应 Provider，按连续日期分段，返回数据再按缺口筛选。`WIND_GAP_ONLY` 不加载 DM 会话。`SKIP` 不访问任何源。重跑同一日精确值不能被近似覆盖，已查量价日仍可补余额。
- [ ] `/start` 提交后派发单一后台执行者并立即返回，不再等待前端第二次点击；兼容的 `/execute` 必须走同一执行权检查，不能启动第二个循环。每券锁内领取、锁外取数、锁内重新验证方案和项目仍 RUNNING 再提交。暂停请求在券边界生效，放弃后不允许迟到写入。启动恢复只在确认无旧执行者后进行。已完成 2/5 时中断，重开只处理后 3 只。原始异常不写入可见状态。
- [ ] 壳层每秒按 ID 读取快照，单一在途，切页不停止工作。新增 DONE 项按实际变化表合并刷新，暂停与终态也发送尾批。每笔成功事务后清理聚合与元数据缓存，不覆盖未应用的选择和日期。进度、暂停、继续、仅重试失败和人工验证不被同一个长请求锁住。
- [ ] `python -m pytest tests/backend/test_providers_base_and_gap.py tests/backend/test_import_engine.py tests/backend/test_dm_only_end_to_end.py -q`。再跑 F 中的向导 E2E，加入延迟、双击、并发、强退、离线、跨页和回滚用例。原先手动点击两次的测试改为验证确认一次即执行，保留逐券写入与暂停断言。

### 0.5 D · Wind 真实读取与无插件降级（本轮仅 macOS）

- [ ] 修改 `backend/app/providers/wind_provider.py`，新增同目录 `wind_mac.py`、`wind_win.py`、`tests/backend/test_wind_drivers.py` 和 `src-tauri/Info.plist`。驱动探测与可用性分开。macOS 支持按应用标识定位 Excel 及非默认卷路径，参考[本机 Wind 探测](../../macos-wind-probe/探测报告.md)。配置 `NSAppleEventsUsageDescription` 后检查包内最终值。Windows 走独立 COM，不调用 osascript。
- [ ] 测试先以假驱动完成 DM_WIND 全流程，验证实际调用了两个驱动接口，不能以降级分支替代。Mac 45 行按 20、20、5 分批，公式结果稳定 3 秒后读取，异常也只关闭本次专用工作簿。Windows 按 §3 Task 2.3 隔离用户已有 Excel。两端都做正控、空值和单位核验。
- [ ] `b_dq_amount=125000000` 元只转换一次为 `12500` 万元。无成交与存量独立判断，交易所券也能补精确余额。超时、正控失败、空字典不得把 Wind 工作记为完成。无驱动时明确告知降级，并按真实发行规模写近似存量；没有发行规模则保留未知。存量验证按近似 → 部分精确 → 精确，量价 `NO_TRADE` 仅免当天。
- [ ] `python -m pytest tests/backend/test_wind_drivers.py tests/backend/test_import_engine.py -q`。本轮在 macOS 核对原始值、标准化值和 SQLite 存储值，保留相同日期供后续 Windows 对账。未获授权时仅跑替身，真实数据列未验。

### 0.6 E · Wind 模板和中债曲线独立入口

- [ ] 新增 `backend/app/services/wind_template_importer.py`、`site/app/src/components/WindTemplateDrawer.jsx` 与 `tests/backend/test_wind_template.py`。在现有路由及适配器接通 §3 Task 2.5 的 download、validate、commit 三个端点。只允许本地已有券的两张 Wind 相关表，陌生券一只即整包拒绝。xlsx 和 csv 均测试冲突、过期、换文件、重复提交及预检后删券。事务只填缺和升级近似，已有精确记录不得覆盖。
- [ ] 在 `backend/app/providers/chinabond_provider.py`、`backend/app/routers/import_routes.py`、`site/app/src/pages/SettingsPage.jsx` 和导入页接通 `POST /api/import/curves/sync`。新增 `tests/backend/test_chinabond_sync.py`，验证 65 天分成 31、31、3，正控失败不改覆盖日期，纯 DM 无 Wind 也能调用。三期云同步仍禁用。
- [ ] `python -m pytest tests/backend/test_wind_template.py tests/backend/test_chinabond_sync.py -q`；再从两个主题的实际控件下载、预检、确认并复核真实表行数。普通包与模板令牌不能互用。

### 0.7 F · 验收与交付

- [ ] 批次 A～E 均先写失败用例、运行对应命令、完成最小修改、再运行至绿。依赖缺失单列。每批交付路径、请求计数、数据库差异和未验项。只在授权后按批提交。以下命令在独立工作副本根目录执行，前后端端口和数据目录均独占。

```bash
source .venv/bin/activate
unset BOND_OBS_E2E_STRESS_DB BOND_OBS_STRESS_DB BOND_OBS_OFFLINE_SOURCE
python -m pytest tests/backend/test_api_dataset.py tests/backend/test_import_engine.py tests/backend/test_dm_only_end_to_end.py -q -rs
npm --prefix site/app test
(cd site/app && npx playwright test --config=playwright.config.mjs phase1-final-hardening phase1-export-scope phase2-import-wizard)
python scripts/verify_phase1_acceptance.py
```

- [ ] 按 §4.1 重建 Sidecar 和桌面包，签名后重新生成 DMG，检查内外哈希、权限声明和三次启停，再对同一产物完成 §4 的七项验收。普通回归与压力回归分开运行。另附真实 DM 新券、已有券增量、真实 Mac Wind（Windows 后置）、断点恢复与补数模板证据。测试用例必须显式选择离线源，并在开设真实源环境前清除测试开关。日志不得含密码、会话或本地令牌。
- [ ] 首期 Windows、无 Python 净机、Apple 公证三项分开报告。公证属于分发状态；双平台实机按总纲判断。若缺设备，只标记相关实机项未验，其余工作继续完成。旧发布数据缺失单列，不能用一期总检代替二期验收。

## 1. HTML 线稿参考置信度边界（T1 / T2 / T3 / T4）

本阶段对应交互线稿 `2026-12-06-ui-wireframe-v3.html` 中的 **数据导入页（`#page-import`，含 4 步向导、单活任务横幅 `#resume-banner`、Wind 补数抽屉 `#wind-template-drawer`）**、**设置页 DM 账号密码、Wind 驱动状态与公共基础设施同步卡（`#page-settings`）** 以及 **左侧栏状态指示区**。

| 置信度等级 | 工程约束定义 | 本阶段具体落点（对照线稿） |
| :--- | :--- | :--- |
| **T1 · 强约束**（对应线稿 `L1`） | **红线级 UI/交互契约**，必须 100% 满足，不得删减或弱化。 | 1. **双皮肤一致性**：向导步骤条、互斥单选卡片、状态点、进度日志框、补数抽屉全部严格复用 `claude-paper` 与 `codex-crisp` CSS 变量及 `tabular-nums` 等宽数字。<br>2. **单活任务锁横幅（`#resume-banner`）**：只要存在未完成方案，顶部横幅必须常驻可见（并在左侧栏“数据导入”入口呈现状态指示点），明确提供“过验证/继续续传”与“放弃方案”操作；未释放锁前严禁新建方案。<br>3. **Step 2 互斥通道单选 + 补 Wind 缺口独立开关**：完整模式（`DM_WIND`）与极速降级模式（`DM_ONLY`）互斥单选；独立复选框 `backfill_wind_gaps` 控制“同时补齐所选区间内已有日期的 Wind 缺口”。<br>4. **Step 3 执行前汇总预估页**：正式开跑前必经此确认步，必须展示待拉取券数分类（`FULL` / `INCREMENTAL` / `WIND_GAP_ONLY` / `SKIP`）、预估增量体量、预估总耗时、超大批次风险预警，以及逐券移出并实时重算能力。<br>5. **设置页 DM 账号密码仅存本机受限加密文件 + Wind 双端驱动状态可见 + 公共基础设施双按钮分层**（零管理员解锁元素）。 |
| **T2 · 弹性布局**（对应线稿 `L2`） | **信息维度与操作能力必须齐全**，具体排布、列宽、抽屉/弹窗形态、筛选条密度可按阶段一实际组件库微调。 | 1. **Step 1 双入口选券与筛选条**：显式点击「查询发行人」后确认主体，再点击「查询债券」读取流通中债券明细（期限默认「不限」，另设「严格大于 1 年」与自定义区间，估值区间、市场多选）与批量粘贴切换；重名/未识别人工确认条；按成交量/成交天数/剩余期限排序、节点日期与存续状态筛选、本地覆盖区间列。<br>2. **Step 4 持久化执行面板**：总进度条、当前券与 Wind 批次进度、实时滚动日志区、“暂停并保留断点”与“仅重试失败项”按钮。<br>3. **Wind 缺口模板补数抽屉（`#wind-template-drawer`）**：下载标准模板（`.xlsx`/`.csv`）、上传预检、分表展示校验通过行数与拦截原因（抽屉或对话框皆可）。 |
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
   - **生产采集依赖严禁引入 Playwright / Puppeteer / Selenium**，**严禁引入 `keyring`**。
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
| **Task 2.1** | OpenBB `Provider + TET` 抽象基类（`backend/app/providers/`）+ 三态缺口计算器 + 封装复用 `workflow/curve_chinabond.py` 中债曲线 Provider | **施工清单** | 无（对齐 Plan 1 Task 1.1） | **Wave 1** | `G3(R3.1/R3.2)`, `G2(R2.3)`, `G5(R5.1)` |
| **Task 2.2** | DM 采集器（复用 `signing.py`/`client.py`/`browser_bootstrap.py`/`collector.py`/`valuation.py`/`dm_source.py`）+ 本机受限加密凭证 + 无头原生 CDP 无感登录与风控弹窗接管 | **施工清单** | `2.1` | **Wave 2**（可与 `2.3` 并行） | `G3(R3.1/R3.3)` |
| **Task 2.3** | Wind 跨平台适配器（增量改造 `wind_excel_fetch/excel.py` Win COM `DispatchEx` + 新增 Mac AppleScript `b_*` 20行/批 + `b_dq_amount` 元→万元换算）+ 复用行权余额与归一化 | **施工清单** | `2.1` | **Wave 2**（可与 `2.2` 并行） | `G3(R3.2)`, `G2(R2.3)` |
| **Task 2.4** | 单活持久化导入引擎、断点续传状态机、执行前预估器 + Wind 模板校验导入器 | **施工清单** | `2.1`, `2.2`, `2.3` | **Wave 3** | `G3(R3.1/R3.2/R3.3/R3.4)` |
| **Task 2.5** | FastAPI `/api/import/*` 与 `/api/settings/dm\|wind` 路由挂载（含 `POST /api/settings/dm/credentials` 与公共曲线次级同步接口） | **施工清单** | `2.4` | **Wave 4** | `G3(R3.1~R3.4)`, `G5(R5.1/R5.2)` |
| **Task 2.6** | 前端 4 步导入向导、重名人工确认、单活横幅、Wind 补数抽屉、DM 账号密码与风控兜底卡、以及公共基础设施双按钮分层 | **施工清单** | `2.5`（UI 骨架可提前用 mock 并行） | **Wave 5** | `G3(R3.1~R3.4)`, `G1(R1.2)`, `G5(R5.1)` |

> **并行路径**：`2.1` 完工后，`2.2`（DM）与 `2.3`（Wind）在独立 worktree 完全并行；`2.6` 的 UI 组件骨架可在 `2.5` 契约锁定后同步开发，待 `2.5` 就绪联调收官。

---

### Task 2.1 · OpenBB `Provider + TET` 抽象基类 + 三态缺口计算器 + 中债官网曲线 Provider

- **任务定位**：`施工清单` ｜ **前置依赖**：无（直接依赖 Plan 1 Task 1.1 Schema v2）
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
    - `dm_missing_dates` 为估值缺口 `T - {trade_date in dm_valuations}`。沿用总纲以估值为增量主标尺。另用 `dm_review_dates: list[str]` 标记有明确分页中断、部分包或逐笔不完整证据的日期，单独展示复核原因，不以逐笔零行推断缺采。仅缺乏历史证据时显示覆盖未知，避免反复全量采集。
    - Wind 银行间缺口（仅 `market == 'IB'` 且 `channel_mode == 'DM_WIND'`）：扫描 `wind_interbank_daily` 中已有 `fetch_status IN ('OK','NO_TRADE')` 的日期集合 `W_done`，缺口为 `T - W_done`（若 `backfill_wind_gaps=False` 则仅取 `dm_missing_dates` 交集；若 `True` 则取全区间 `T - W_done`）；
    - Wind 存量缺口（`channel_mode == 'DM_WIND'`）：扫描 `historical_outstanding` 中 `is_approx = 0` 的日期集合 `O_exact`，缺口为 `(T if backfill_wind_gaps else dm_missing_dates) - O_exact`（含未查日与 `is_approx = 1` 近似日）。
- `backend/app/providers/chinabond_provider.py`
  - `class ChinaBondProvider(BaseProvider)`：**明确封装复用仓库既有 `workflow/curve_chinabond.py`**（直接复用其 `queryTree` / `searchYc` 官网接口调用、新增每段不超过 31 天的调度、退避重试逻辑与 `check_control` 正对照校验），**严禁从零重写**；
  - 强调中债曲线为**纯公开 HTTP 直拉、完全不依赖 Wind**（无 Wind 的纯 DM 环境同样可独立调用）；
  - `transform_data(raw, query) -> NormalizedBatch`：将 `workflow/curve_chinabond.py` 返回的曲线元数据与收益率点位标准化映射至 `curve_registry` 与 `benchmark_curves`（`curve_id`, `trade_date`, `tenor_years`, `yield_pct`）。

#### 2. 简明 TDD 核心用例清单（Red → Verify）
- **测试文件**：`tests/backend/test_providers_base_and_gap.py`
  1. `test_tet_pipeline_executes_in_strict_order()`：验证 `fetch()` 严格按 `transform_query → extract_raw → transform_data` 顺序执行，且拒绝 `NaN`/`Infinity` 载荷。
  2. `test_gap_planner_skips_wind_ok_and_no_trade_dates(golden_db)`：对黄金样本 `232680045.IB`（含 `NO_TRADE`）与 `232480007.IB`（缺 >=15 日）调用 `compute_bond_gap`，断言 `NO_TRADE` 与 `OK` 日期 100% 计入 `skipped_ok_or_notrade_days` 且不出现在 `wind_ib_missing_dates`。
  3. `test_gap_planner_detects_is_approx_for_wind_backfill(golden_db)`：对 `240531.SH`（在隔离副本补齐 2025-01-02 当日估值，限定当日且 `is_approx=1`）在 `channel_mode='DM_WIND', backfill_wind_gaps=True` 下返回 `action_type='WIND_GAP_ONLY'` 且全部近似日期进入 `wind_out_missing_dates`。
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


#### 4. Task 2.1 施工清单与验收标准 / 测试要点

以下路径和命令均从阶段一验收通过的集成工作树根目录执行，激活该仓 `.venv`。各节先逐条把本任务 §2 的具名用例写入指定测试文件，再按下列示例分段跑红、实现、跑绿。只用 `tests/backend/conftest.py` 的 `golden_db` 临时副本（返回 `Path`）、假时钟、内存响应与受控子进程替身。禁止向 `backend/resources/golden_observatory.sqlite` 写入。所有预期结果均待执行验证。

- [ ] **写红测** 新建 `tests/backend/test_providers_base_and_gap.py`。补以下边界，另用记录调用顺序的假 Provider 断言 TET 各执行一次，给各槽嵌套传入 `nan`、`inf`、`-inf` 均应失败。

```python
from contextlib import closing
from backend.app.db.connection import open_connection
from backend.app.providers.gap_planner import compute_bond_gap

def test_golden_gap_switch(golden_db):
    with closing(open_connection(golden_db)) as db:
        def gap(code, start, end, backfill):
            row = db.execute('SELECT * FROM bonds WHERE bond_code=?', (code,)).fetchone()
            return compute_bond_gap(db, dict(row), start, end, 'DM_WIND', backfill)
        ib = gap('232680045.IB', '2026-01-04', '2026-01-06', True)
        assert (ib.skipped_ok_or_notrade_days, ib.wind_ib_missing_dates) == (3, [])
        day = '2025-01-02'
        db.execute('INSERT OR IGNORE INTO dm_valuations(bond_code,trade_date,imported_at) VALUES(?,?,?)',
                   ('240531.SH', day, '2026-12-01T00:00:00Z'))
        assert gap('240531.SH', day, day, False).action_type == 'SKIP'
        fixed = gap('240531.SH', day, day, True)
        assert (fixed.action_type, fixed.wind_out_missing_dates) == ('WIND_GAP_ONLY', [day])
```

- [ ] **确认红灯** `python -m pytest tests/backend/test_providers_base_and_gap.py -q` 应报缺少 `backend.app.providers` 或规划函数。`240531.SH` 当天原有近似存量却没有估值，补一行仅为隔离 Wind 分支，不能修改黄金资源。
- [ ] **建模型** 新建 `backend/app/providers/__init__.py`、`backend/app/providers/base.py`。按本任务第 1 节签名实现注册表与模板方法，注册重名拒绝。为 `NormalizedBatch` 补 `market_calendar` 第九槽（本期只读日历，默认空），各槽独立默认列表、拒绝未知字段，遍历嵌套 dict/list 做有限性检查。保留按表输出的成本是显式映射列，收益是禁止来源串表。
- [ ] **算缺口** 新建 `backend/app/providers/gap_planner.py`。读 `backend/resources/schema.sql:2–112` 对应表，按市场、代码和日期范围批量取集合。发行日可空，裁剪无交集直接 `SKIP`，区间缺少日历依据则返回可定位的日历错误。统一两个 Wind 集合的开关语义，避免关闭补缺时偷偷查旧存量。

```python
dm = T - valued
scope = (T if backfill_wind_gaps else dm) if channel_mode == 'DM_WIND' else set()
ib = scope - W_done if market == 'IB' else set()
out = scope - O_exact
skipped = len(T & W_done) if market == 'IB' and channel_mode == 'DM_WIND' else 0
```

  预估、创建与恢复共用该函数。`dm = T - valued` 只决定新增日期，DM 实际读取 `dm | set(dm_review_dates)`；仅复核旧逐笔时不扩大 Wind 范围。估值、逐笔和交易所聚合分开记录完成状态。将已收齐的窗口、分页终止证据与数据来源随 DONE 写入 `checkpoint_json`。指定日期删除后重新按实际剩余行规划，旧断点不能证明已删除数据仍存在。普通历史包未提供的覆盖事实不得伪造为完成。禁止新增业务表或把断点随包导出。

  输出日期升序。存在 DM 缺口或明确待复核日时新券 `FULL`、已收录券 `INCREMENTAL`，否则有 Wind 缺口为 `WIND_GAP_ONLY`，均空为 `SKIP`。`OK` 与 `NO_TRADE` 仅免查同日量价，不能遮蔽同日存量缺口。
- [ ] **锁住曲线边界** 同一测试文件增加 `test_curve_windows`，先跑 `python -m pytest tests/backend/test_providers_base_and_gap.py -k curve_windows -q`，预期缺少 `split_windows`。

```python
def test_curve_windows():
    from backend.app.providers.chinabond_provider import split_windows
    assert list(split_windows('2026-01-01', '2026-03-06')) == [
        ('2026-01-01', '2026-01-31'), ('2026-02-01', '2026-03-03'),
        ('2026-03-04', '2026-03-06')]
```

- [ ] **抽取公开 HTTP 内核** 修改 `workflow/curve_chinabond.py:76–145`，将原 `collect` 与新 Provider 共用的查询提成 `fetch_window(registry: list[dict], baseline: list[dict], start: str, end: str, control_day: str) -> list[dict]`。保留 CLI 工作簿与证据输出在外层。新建 `backend/app/providers/chinabond_provider.py`，实现 `split_windows(start: str, end: str)` 和 `ChinaBondProvider`。从只读库取 `family/curve_id/tenors_json`，按官网树唯一同名叶节点解析 `provider_code`，避免把本地 ID 当官网代码。取窗口前已存完整日作正控，映射 `tenor_years/yield_pct` 到 `tenor/value`，无基准、重名或 `check_control` 返回非空列表均拒绝该次写入。复用 `post` 退避，每个 31 天窗口另带正控日，`searchYc` 每次最多 6 个日期。65 天验收计 **3 个窗口**，实际 HTTP 数随曲线数和正控变化。用假 `post` 断言正控错一节点时零批次提交；完整节点才推进 `coverage_end`。额外对照请求换取来源一致性。
- [ ] **绿灯** `python -m pytest tests/backend/test_providers_base_and_gap.py tests/test_curve_source.py -q` 全绿，旧 CLI 测试无退化。
- [ ] **提交** `git add backend/app/providers/__init__.py backend/app/providers/base.py backend/app/providers/gap_planner.py backend/app/providers/chinabond_provider.py workflow/curve_chinabond.py tests/backend/test_providers_base_and_gap.py && git commit -m 'feat: unify provider batches and plan source gaps'`

---

### Task 2.2 · DM 采集器（复用既有内核）+ 本机受限加密凭证 + 无头原生 CDP 无感登录与风控弹窗接管

- **任务定位**：`施工清单` ｜ **前置依赖**：`Task 2.1`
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
| 生产采集排除 Playwright 与 `keyring`；完整复用 `signing.py` MD5 签名、`client.py`、`browser_bootstrap.py`、`collector.py`、`valuation.py` 与 `dm_source.py` 且去除中间文件落盘；日常以无头 Chrome + 原生 CDP 自动填表无感登录，仅遇验证码/风控/超时才切同一 Profile 的可见独立窗口；凭证本机受限加密存储。 | 1. 生产采集依赖 `playwright\|selenium\|puppeteer\|keyring` 静态扫描命中数 = `0`；<br>2. 凭证落盘权限（Unix `0600` / Win DPAPI 调用）合规率 = `100%`，明文密码回显次数 = `0`；<br>3. 默认无头启动包含 `--headless=new` + 独立 `--user-data-dir` + `--host-resolver-rules` 命中率 = `100%`，风控回退可见窗口复用同一 Profile 命中率 = `100%`；<br>4. HTTP 请求按 `signing.py` 计算签名的覆盖率 = `100%`，中间落盘文件数 = `0`；<br>5. 同秒 3 笔成交重跑 2 次 `dedup_hash` 交集 = `3`，交易所日聚合 `trade_count` 误差 = `0`。 |


#### 4. Task 2.2 施工清单与验收标准 / 测试要点

**接口** 消费 Task 2.1 `BondGapPlan` 与 `BaseProvider.fetch(params)`，输出 `NormalizedBatch` 或 `DMAuthRequiredError`。`DMCDPSessionManager` 输出供 `DmApiClient` 使用的会话字典，含 `cookies/device_id/v/qIntl/brokerPermissionSet`。旧命令行采集与桌面采集共享协议解析，桌面路径全程不读 `.env` 或旧明文会话。

- [ ] **写红测** 新建 `tests/backend/test_dm_provider_and_cdp.py`，将 `BOND_OBS_DATA_DIR` 设为 `tmp_path` 的自动夹具覆盖整份测试。以下使用虚构值，Windows 分支以可逆假 DPAPI 替代系统调用并断言调用次数。

```python
import os
import pytest

@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    monkeypatch.setenv('BOND_OBS_DATA_DIR', str(tmp_path))

def test_credential_ciphertext(tmp_path):
    from backend.app.providers import dm_credentials as store
    secret = 'dummy-only-8ba11'
    store.save_dm_credentials('local@example.invalid', secret)
    file = tmp_path / 'dm_credentials.enc'
    assert secret.encode() not in file.read_bytes()
    assert store.load_dm_credentials() == ('local@example.invalid', secret)
    assert secret not in repr(store.get_dm_credential_summary())
    if os.name != 'nt':
        assert file.stat().st_mode & 0o777 == 0o600
    store.clear_dm_credentials()
    assert store.load_dm_credentials() is None
```

- [ ] **确认红灯** `python -m pytest tests/backend/test_dm_provider_and_cdp.py -k credential_ciphertext -q` 预期缺 `dm_credentials`。
- [ ] **凭证落盘** 修改 `requirements.txt`，锁定经目标 Python 验证的 `cryptography` 与 `websocket-client` 版本，沿用现有 `httpx`。新建 `backend/app/providers/dm_credentials.py` 实现本任务第 1 节的保存、读取、摘要、清除。Unix 用 `AESGCM`、每次随机 12 字节 nonce、文件类型与版本作附加认证数据，独立随机 32 字节密钥文件 `dm.key` 以排他创建和 `0600` 保护；Windows 用当前用户 DPAPI。受限临时文件写完原子替换，损坏、密钥丢失或权限异常时拒绝加载。Unix 同账户能访问密钥，须明确此边界，不能宣称 `chmod` 等价于加密。账户变化清除旧会话，凭证和会话都清除后移除本机密钥。
- [ ] **锁定原协议** 同一测试文件加入下例，并用注入 `httpx.MockTransport` 的假客户端覆盖连续 401、403、验证码、普通 5xx。仅前三类触发一次静默刷新，第二次鉴权失败抛 `DMAuthRequiredError`。`python -m pytest tests/backend/test_dm_provider_and_cdp.py -k 'signed or headless' -q` 应先因缺 `dm_provider` 或 `dm_cdp` 失败。

```python
def test_signed_search():
    import httpx
    from backend.app.providers.dm_provider import make_dm_client
    from workflow.vendor.dm_history_mcp.signing import compute_sign
    def reply(request):
        query = dict(request.url.params)
        sign = query.pop('sign')
        assert set(query) == {'timestamp', 'v', 'qIntl'}
        assert sign == compute_sign(query, 'unit-device')
        return httpx.Response(200, json={'code': 0, 'data': {'list': []}})
    session = dict(device_id='unit-device', v='1', qIntl='0', cookies={}, brokerPermissionSet=[])
    client = make_dm_client(session, transport=httpx.MockTransport(reply))
    try:
        assert client.search('测试') == {'list': []}
    finally:
        client.close()
```

- [ ] **接入原生 CDP** 修改 `workflow/vendor/dm_history_mcp/browser_bootstrap.py:16–36`，提取 `start_browser(config, *, profile_dir, headless)` 返回自建进程句柄，保留旧 `ensure_browser(config)` 入口。现有路径硬编码 `chrome-profile` 且未返回句柄，需显式传 `dm-chrome-profile`。修改 `workflow/vendor/dm_history_mcp/session.py` 抽出可复用会话字段校验并替换浏览器自动化依赖。新建 `backend/app/providers/dm_cdp.py`，按 §1 实现 45 秒无头、300 秒人工流程。只连接自建回环调试端口，校验目标域后才填表，参数独立 JSON 编码。复用 `Network` 事件中的签名元数据和权限列表，单独 Cookie 不算成功。互斥关闭无头进程后再开同 Profile 可见窗口，超时清理自建进程。清登录态时同步清专属 Profile 中站点数据，避免重新载入旧账户。额外串行等待换取 Profile 不争用。
- [ ] **复用 HTTP 和聚合** 新建 `backend/app/providers/dm_provider.py`，`make_dm_client(session: dict, *, transport=None) -> DmApiClient` 直传 `transport`。`device_id` 参与 `compute_sign`，不额外拼 URL。复用 `workflow/dm_source.py::normalize_name/dm_windows/exact_bond`、`workflow/vendor/dm_history_mcp/collector.py::collect` 和 `workflow/vendor/dm_history_mcp/valuation.py`，绕开写审计文件的 `DMSource.collect`。按窗口收齐分页再对整券调用一次 `assign_dedup_hashes(rows)`，同时间桶不能分页面重置。交易所按日聚合有效成交量、金额及加权净价，缺少必要量价时保留空值；`DM_ONLY` 仅有有效 `issue_size_wan` 才写近似。搜索结果按标准代码去重，排除转债和 ABS，重名返回候选供人工确认。现有 `DmApiClient.search` 固定 `pageSize=5`，在 `workflow/vendor/dm_history_mcp/client.py:33–37` 增加兼容默认值的 `page_size` 参数供主体搜索传 20，不能把单页联想当发行人全量券。主体券列表及估值接口以脱敏录制契约验证分页、身份与字段，缺少对应响应证据时列为实机待验，禁止虚构线上路径。
- [ ] **绿灯** `python -m pytest tests/backend/test_dm_provider_and_cdp.py tests/test_dm_only.py -q` 全绿。检查异常、摘要与 `caplog` 无密码、Cookie、签名或完整 CDP 载荷，假进程全部退出。
- [ ] **提交** `git add requirements.txt backend/app/providers/dm_credentials.py backend/app/providers/dm_cdp.py backend/app/providers/dm_provider.py workflow/vendor/dm_history_mcp/browser_bootstrap.py workflow/vendor/dm_history_mcp/session.py workflow/vendor/dm_history_mcp/client.py tests/backend/test_dm_provider_and_cdp.py && git commit -m 'feat: isolate local DM sessions and reuse signed collection'`

---

### Task 2.3 · Wind 跨平台适配器（增量改造 Win COM `DispatchEx` + 新增 Mac AppleScript `b_*` 20行/批）+ 降级与补缺

- **任务定位**：`施工清单` ｜ **前置依赖**：`Task 2.1`（与 `Task 2.2` 并行）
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
    - `wind_interbank_daily`：显式调用 `convert_yuan_to_wan` 将 `b_dq_amount`（元）除以 `10000` 转为 `amount_wan`（万元），结合 `workflow/normalize.py` 完成口径归一化；仅当已确认当日无成交且三指标全为 `None` 时写入 `fetch_status='NO_TRADE'`, `avg_clean_price=None`, `face_volume_wan=None`, `amount_wan=None`；查询完成且有有效值时写入 `fetch_status='OK'`，未确认、超时、错误或正控失败时不写量价行；
    - `historical_outstanding`：复用 `workflow/exercise_balance.py` 计算行权后存量余额，写入 `is_approx=0`、`source_label='Wind Excel'`。
- **macOS 打包权限**：更新 `src-tauri/Info.plist`（或打包模板）声明 `NSAppleEventsUsageDescription`。

#### 2. 简明 TDD 核心用例清单（Red → Verify）
- **测试文件**：`tests/backend/test_wind_drivers.py`
  1. `test_win_com_driver_uses_coinitialize_dispatchex_and_preserves_wdf_control(monkeypatch)`：mock `pythoncom` 与 `win32com.client`，断言按序调用 `CoInitialize → DispatchEx("Excel.Application") → WDF.Addin 校验 → verify_control → Quit → CoUninitialize`，且即使中途抛异常也必执行 `CoUninitialize`，零调用 `GetActiveObject`，错误码分类与 3 秒稳态保留。
  2. `test_mac_applescript_batches_20_rows_and_waits_3s_stability(monkeypatch)`：输入 45 个交易日，mock `osascript` 返回前两次含 `#N/A`、后连续稳定 3 秒，断言恰好拆为 3 批（20 + 20 + 5）且均使用 `b_*` 公式，最终结果零 `#N/A`。
  3. `test_mac_permission_denied_returns_actionable_error(monkeypatch)`：模拟 `osascript` 返回 `-1743` 授权拒绝，断言抛出含系统设置引导的 `WindDriverUnavailableError`。
  4. `test_wind_transform_converts_b_dq_amount_yuan_to_wan_and_emits_no_trade()`：输入 `b_dq_amount = 125_000_000.0`（元）的成交日与明确确认的无成交日（超时或单独 `#N/A` 不落行），断言成交日 `fetch_status='OK'` 且 `amount_wan == 12500.0`（精准 ÷ 10000），无成交日 `fetch_status='NO_TRADE'` 且三数值列全为 `None`，直接写入 Plan 1 SQLite 通过 CHECK 约束。
  5. `test_wind_backfill_reuses_exercise_balance_and_upgrades_is_approx(golden_db)`：复用 `workflow/exercise_balance.py` 与 `workflow/normalize.py` 生成存量批次，对 `240531.SH`（原 `is_approx=1`）写入 Wind 精确存量后，断言同 `(bond_code, trade_date)` 记录升级为 `is_approx=0`、`source_label='Wind Excel'`，无重复行。
- **Verify 命令**：
  ```bash
  pytest tests/backend/test_wind_drivers.py -v
  ```

#### 3. 定性 + 定量验收标准表

| 定性效果（Qualitative） | 定量可检验指标（Quantitative） |
| :--- | :--- |
| Windows COM 增量改造自 `wind_excel_fetch/excel.py` 与 `wind_source.py`，与用户日常 Excel 物理隔离且零僵尸进程，完整保留 `WDF.Addin`、`verify_control`、3 秒稳态与错误码分类；macOS AppleScript 按 20 行/批 + 稳定 3 秒执行 `b_*` 公式；`b_dq_amount` 元→万元（÷10000）换算与行权余额归一化口径 100% 一致；`NO_TRADE` 严格空值落库，事后补缺精准升级 `is_approx=1`。 | 1. `wind_win.py` 中 `GetActiveObject` 出现次数 = `0`，`CoInitialize`/`CoUninitialize`/`DispatchEx`、`WDF.Addin` 与 `verify_control` 覆盖率 = `100%`；<br>2. `wind_mac.py` `BATCH_SIZE == 20`、`STABLE_SECONDS >= 3.0`，45 日任务分批数 `== 3`，落盘 `#N/A` 数量 = `0`；<br>3. `b_dq_amount` 元→万元（÷ 10000）换算测试误差 = `0`；<br>4. `NO_TRADE` 行数值列非空数 = `0`；补缺升级后 `240531.SH` `is_approx=1` 残留行数 = `0`。 |


#### 4. Task 2.3 施工清单与验收标准 / 测试要点

**接口** 输入 `BondGapPlan.wind_ib_missing_dates` 与 `wind_out_missing_dates`，分别请求两组指标。驱动返回原始单位、日期和查询完成证据。`WindProvider` 只输出两张 Wind 相关表，驱动不可用交给 Task 2.4 降级。区分未安装和正控失败，避免把数据异常写成无成交。

- [ ] **写红测** 新建 `tests/backend/test_wind_drivers.py`，测试新增纯函数 `normalize_ib_day(bond_code: str, row: dict, imported_at: str) -> dict | None`。补充以 `open_connection(golden_db)` 写入返回行、反查 SQLite 空值与约束的断言。

```python
def test_confirmed_blank_and_unresolved_are_different():
    from backend.app.providers.wind_provider import normalize_ib_day
    def parse(**values):
        return normalize_ib_day('232480007.IB', {'trade_date': '2026-01-05', **values},
                                '2026-12-01T00:00:00Z')
    assert parse(confirmed=False, b_dq_amount='#N/A') is None
    blank = parse(confirmed=True, b_dq_amount=None, b_dq_volume=None, b_dq_avgprice=None)
    assert blank['fetch_status'] == 'NO_TRADE'
    assert all(blank[k] is None for k in ('amount_wan', 'face_volume_wan', 'avg_clean_price'))
    trade = parse(confirmed=True, b_dq_amount=125_000_000, b_dq_volume=100, b_dq_avgprice=99)
    assert (trade['fetch_status'], trade['amount_wan']) == ('OK', 12500.0)
```

- [ ] **确认红灯** `python -m pytest tests/backend/test_wind_drivers.py -q` 预期缺 `wind_provider`、驱动类或函数。
- [ ] **拆分单位与状态** 新建 `backend/app/providers/wind_base.py` 和 `backend/app/providers/wind_provider.py`。先检查正控、指标完整度和原错误分类，未确认日不写，向引擎报告未完成；仅稳态已确认空值可判 `NO_TRADE`。`workflow/wind_source.py:68` 已传 `b_dq_volume` 参数 10000，面额直接取 `volume_face10000`。`workflow/normalize.py:121–129` 的 `amount1` 比例为 1，`historical_outstanding` 比例为 10000。统一映射如下，避免双重缩放。

```python
amount_wan = convert_yuan_to_wan(parse_wind_cell_value(row['b_dq_amount']))
# normalize 已把余额转换为万元
outstanding_wan = quantity['balance']
```

  以 `workflow/exercise_balance.py::attach_exercise_balance(item, quantities, open_days, closed_days, None)` 判读行权窗口。该函数更新 `item`，精确余额仍取归一化 `quantity`，不可用行权推断补造余额。
- [ ] **Windows 隔离（后置）** 修改 `workflow/vendor/wind_excel_fetch/excel.py:28–62,178` 和 `workflow/wind_source.py:88–155` 支持注入已初始化的 Excel 实例，默认创建也用 `DispatchEx`。新建 `backend/app/providers/wind_win.py`，`_excel_session()` 统一拥有 COM 线程、工作簿和自建应用退出责任。先记录既有 PID，核实窗口归属，异常时也按本任务第 1 节逆序释放，无法确认归属时禁止终止。假 `verify_control` 抛错时断言 `Quit` 和 `CoUninitialize` 各一次，初始化失败不作未配对清理。
- [ ] **macOS 采样** 新建 `backend/app/providers/wind_mac.py` 与 `src-tauri/Info.plist`。固定脚本由参数接收校验后的代码和 ISO 日期，只关自建工作簿。写 `NSAppleEventsUsageDescription` 说明读取 Wind 数据需控制 Excel。注入单调时钟，45 天拆成 `20,20,5`；用 `#N/A → 10 → 11 → 连续 3 秒 11` 证明跳变重置计时，超时不写，`-1743` 指向系统设置的自动化权限。多等 3 秒换取异步公式稳定性。
- [ ] **绿灯** `python -m pytest tests/backend/test_wind_drivers.py tests/test_wind_source.py tests/test_exercise_balance.py tests/backend/test_exercise_balance_cross_market.py -q` 全绿。此处 `240531.SH` 用测试事务校验精确行满足 DDL，正式仓储更新与防回退在 Task 2.4 验收，避免反向依赖。
- [ ] **提交** `git add backend/app/providers/wind_base.py backend/app/providers/wind_win.py backend/app/providers/wind_mac.py backend/app/providers/wind_provider.py workflow/vendor/wind_excel_fetch/excel.py workflow/wind_source.py src-tauri/Info.plist tests/backend/test_wind_drivers.py && git commit -m 'feat: isolate Wind drivers and normalize confirmed observations'`

---

### Task 2.4 · 单活持久化导入引擎、断点续传状态机、执行前预估器 + Wind 模板校验导入器

- **任务定位**：`施工清单` ｜ **前置依赖**：`Task 2.1`, `Task 2.2`, `Task 2.3`
- **对应 Spec**：`G3(R3.1/R3.2/R3.3/R3.4)`

#### 1. 精确文件与核心类/函数签名
- `backend/app/services/import_estimator.py`
  - `estimate_import_plan(conn, bond_metas: list[dict], date_start: str, date_end: str, channel_mode: Literal["DM_WIND","DM_ONLY"], backfill_wind_gaps: bool) -> PlanEstimateResult`：
    - 纯只读、不写库、不占单活锁；调用 `backend/app/providers/gap_planner.py::compute_bond_gap` 汇总 `counts`（`FULL`/`INCREMENTAL`/`WIND_GAP_ONLY`/`SKIP`）、`estimated_rows`、`estimated_bytes`、`estimated_seconds`（含 DM 与 Wind 分项耗时）、`risk_level: Literal["LOW","WARN","HIGH"]`（`> 500` 只或 `> 1800s` 为 `HIGH`）及逐券明细 `items[]`。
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


#### 4. Task 2.4 施工清单与验收标准 / 测试要点

**接口** `estimate_import_plan` 和 `create_and_start_plan` 共享已确认的 `bond_metas/date_start/date_end/channel_mode/backfill_wind_gaps`。`ImportPlanEngine(db_path: Path, providers: ProviderRegistry, *, submit, on_commit)` 接收单工作线程的 `submit(callable, plan_id)` 和写后回调 `on_commit(bond_codes: list[str], tables: list[str])`。测试把提交函数换成队列，显式推进执行点，无需等待真实线程或浏览器。数据库沿用 `backend/resources/schema.sql:118–153`，不新增运行表。

##### A. 预估与写入边界

- [ ] **写红测** 新建 `tests/backend/test_import_engine_and_template.py`，保留以下导入供 B、C 段复用。600 只券用不同代码，避免去重后无法触发预警。

```python
from contextlib import closing
import pytest
from backend.app.db.connection import open_connection

def test_readonly_estimate(golden_db):
    from backend.app.services.import_estimator import estimate_import_plan
    with closing(open_connection(golden_db, readonly=True)) as db:
        metas = [dict(bond_code=f'{900000+i}.IB', market='IB', issue_date='2025-01-01',
                      short_name=f'测试{i}', issuer='测试主体') for i in range(600)]
        result = estimate_import_plan(db, metas, '2026-01-05', '2026-01-05', 'DM_ONLY', False)
        assert result.counts['FULL'] == 600 and result.risk_level == 'HIGH'
        assert db.total_changes == 0
```

- [ ] **红灯** `python -m pytest tests/backend/test_import_engine_and_template.py -k readonly_estimate -q` 应报缺 `import_estimator`。
- [ ] **实现预估** 新建 `backend/app/services/import_estimator.py`。标准代码去重后按 Task 2.1 逐券规划，输出本任务第 1 节的 `PlanEstimateResult`。估算行数按新增主档、估值日、预计逐笔、交易所聚合日、量价日、存量日分别累计，逐笔密度优先用本机同市场有估值日期上的平均成交笔数。将样本行宽、DM 每窗口耗时和 Wind 每批耗时集中为可注入参数；用固定参数测试 `estimated_bytes` 和 `estimated_seconds` 分项合计，明确估值依据，禁止使用线稿演示数。`>500` 券或 `>1800` 秒为 `HIGH`，未达 HIGH 且达到 250 只或 900 秒时建议为 `WARN`，其余 `LOW`。按本机数据估算会随样本调整，开跑前必须重新计算缺口。
- [ ] **写仓储红测** 同一测试文件添加以下用例，运行 `python -m pytest tests/backend/test_import_engine_and_template.py -k exact_wins -q` 应缺仓储模块。

```python
def test_exact_wins(golden_db):
    from backend.app.providers.base import NormalizedBatch
    from backend.app.db.import_repository import write_batch
    with closing(open_connection(golden_db)) as db, db:
        row = dict(bond_code='240531.SH', trade_date='2025-01-02', outstanding_wan=123,
                   is_approx=0, source_label='Wind Excel', imported_at='2026-12-01T00:00:00Z')
        for data in (row, row, dict(row, is_approx=1, outstanding_wan=456, source_label='DM发行规模近似')):
            write_batch(db, NormalizedBatch(historical_outstanding=[data]))
        rows = db.execute("SELECT outstanding_wan,is_approx FROM historical_outstanding WHERE bond_code='240531.SH' AND trade_date='2025-01-02'")
        assert [tuple(r) for r in rows] == [(123, 0)]
```

- [ ] **实现写入** 新建 `backend/app/db/import_repository.py::write_batch(conn, batch: NormalizedBatch) -> dict[str,int]`。按固定列白名单参数化写入，先主档和曲线登记后子表，返回各表实际变更数。`dedup_hash` 冲突不重复插入，禁止主表 `REPLACE` 触发级联删除。已查量价不覆盖，存量仅允许近似升级精确。事务由调用方控制，仓储不得自行提交，代价是每个调用点必须显式管理回滚。

```sql
ON CONFLICT(bond_code, trade_date) DO UPDATE SET
  outstanding_wan=excluded.outstanding_wan, is_approx=0,
  source_label=excluded.source_label, imported_at=excluded.imported_at
WHERE historical_outstanding.is_approx=1 AND excluded.is_approx=0
```

- [ ] **绿灯与提交** `python -m pytest tests/backend/test_import_engine_and_template.py -k 'readonly_estimate or exact_wins' -q` 两项通过。`git add backend/app/services/import_estimator.py backend/app/db/import_repository.py tests/backend/test_import_engine_and_template.py && git commit -m 'feat: estimate imports and guard per-source writes'`

##### B. 单活锁、崩溃与任务控制

- [ ] **写红测** 在同一测试文件加入原六项中的单活、风控和失败重试用例，再写下列真实约束测试。从两条独立连接抢建时断言恰有一项成功，另一项携带胜出 `plan_id`。

```python
def test_restart_keeps_active_lock(golden_db):
    from backend.app.services.import_engine import recover_interrupted
    with closing(open_connection(golden_db)) as db:
        with db:
            db.execute("""INSERT INTO import_plans(plan_id,status,channel_mode,date_start,date_end,
                       total_bonds,completed_bonds,created_at,updated_at)
                       VALUES('p','RUNNING','DM_ONLY','2026-01-05','2026-01-05',2,1,'t','t')""")
            db.executemany("""INSERT INTO import_plan_items(plan_id,bond_code,action_type,status,updated_at)
                           VALUES('p',?,'FULL',?,'t')""", [('A.IB','DONE'), ('B.IB','RUNNING')])
        recover_interrupted(db)
        recover_interrupted(db)
        assert tuple(db.execute("SELECT status,completed_bonds FROM import_plans WHERE plan_id='p'").fetchone()) == ('PAUSED_USER', 1)
        assert dict(db.execute("SELECT bond_code,status FROM import_plan_items WHERE plan_id='p'")) == {'A.IB':'DONE','B.IB':'PENDING'}
```

- [ ] **红灯** `python -m pytest tests/backend/test_import_engine_and_template.py -k 'restart or single_active or captcha or partial_failure' -q` 预期缺 `import_engine`。
- [ ] **建锁与恢复** 新建 `backend/app/services/import_engine.py`。`recover_interrupted(conn) -> None` 只在单实例启动、确认旧 worker 已退出时执行，事务内仅将中断的 `RUNNING` 方案转 `PAUSED_USER`，对应 `RUNNING` 券回 `PENDING`。`create_and_start_plan` 用 `BEGIN IMMEDIATE` 查活跃项、插入方案和券，提交后才入队。仅单活唯一索引冲突映射 `ActivePlanConflictError`。`SKIP` 对应 `SKIPPED`，单列 `skipped_bonds`，`total_bonds` 包含全部，完成度按 `DONE + SKIPPED` 计算。`checkpoint_json` 存序号、标准化元数据、日期切片及已持久化边界，不含凭证；重启只跳过已提交数据，未提交子段须重拉，增加有限重算以保证原子性。
- [ ] **逐券执行** worker 自开 `open_connection(db_path, verify=False)`，领取一券后结束短事务，锁外调用 Provider。`DM_ONLY` 不探测 Wind；完整模式下 `WindDriverUnavailableError` 改用 DM 近似并报告降级，已知本地发行规模可复用，正控失败不得伪造结果。落库前 `BEGIN IMMEDIATE` 重查方案和该券仍为 `RUNNING`，再调用 `write_batch`，下列更新和业务表同事务，任一步失败全部回滚。提交后才发变更通知。

```python
changed = conn.execute("""UPDATE import_plan_items SET status='DONE',checkpoint_json=?,updated_at=?
    WHERE plan_id=? AND bond_code=? AND status='RUNNING'""", (checkpoint, now, plan_id, code))
if changed.rowcount != 1:
    raise RuntimeError('stale import item')
conn.execute("UPDATE import_plans SET completed_bonds=completed_bonds+1,updated_at=? WHERE plan_id=?",
             (now, plan_id))
```

- [ ] **控制与回滚** 依本任务第 1 节实现暂停、风控、继续、重试与放弃。风控先提交暂停再异步打开人工窗口；用户暂停在券边界生效；重试只将失败项转待办并同步清错误及重算计数。重复继续不得重复派工，放弃后迟到的旧 worker 不得写业务表或改终态。`subscribe_events` 只保留有界脱敏日志，订阅断开不取消导入。用 SQLite `BEFORE UPDATE OF status ON import_plan_items` 临时触发器在 `NEW.status='DONE'` 时 `RAISE(ABORT,'injected')`，断言业务行数和完成数均未增加，已完成券未损失。
- [ ] **绿灯与提交** `python -m pytest tests/backend/test_import_engine_and_template.py -k 'restart or single_active or captcha or partial_failure or rollback or abandon' -q` 全绿，5 券风控续跑和失败重试各自只重试目标券。`git add backend/app/services/import_engine.py tests/backend/test_import_engine_and_template.py && git commit -m 'feat: resume single-active imports at committed bond boundaries'`

##### B.1 断网、重启和可恢复错误

- [ ] 在 `tests/backend/test_import_engine_and_template.py` 增加 `test_disconnect_requeues_current_bond`、`test_restart_twice_preserves_done`、`test_commit_notification_failure_keeps_done`。先运行 `python -m pytest tests/backend/test_import_engine_and_template.py -k 'disconnect or restart_twice or notification_failure' -q`，分别注入第 3 券全局断网、两次启动恢复和事务提交后回调抛错。
- [ ] 在 `backend/app/services/import_engine.py` 实现下表转换。外部 I/O 期间不占写锁。恢复按项目状态重算计数，`skipped_bonds` 从 `SKIPPED` 派生，不能写入不存在的列。重启后的未提交内存结果重新拉取，已提交券不得再次请求。回调失败由下一次快照补发状态，禁止将已提交券回退为失败。

| 原因 | 项目与方案状态 | 后续动作 |
|---|---|---|
| 单券数据异常或局部重试耗尽 | 当前券 FAILED，后续券继续，批末 PAUSED_USER | 重试失败项或明确放弃 |
| 明确的全局断网、休眠导致源连接整体中断 | 未提交券 PENDING，方案 PAUSED_USER | 恢复连接后由用户继续，禁止批量标失败 |
| 需要人工验证 | 未提交券 PENDING，方案 PAUSED_CAPTCHA | 用户自行完成验证，复核连接后继续 |
| 无 Wind 驱动 | 按降级策略记录实际通道及原因 | 可用 DM 近似存量，未查量价仍缺失 |
| Wind 正控失败、超时或结果未确认 | 当前券失败并保留原数据 | 可重试，不写 NO_TRADE 或精确余额 |

- [ ] 同一命令复跑。5 只券在第 3 只中断时，恢复前状态计数须为 `DONE=2, PENDING=3`，继续后只请求后 3 只。对所有控制接口验证重复请求不会重复派工，放弃后迟到事务写入 0 行。

##### C. Wind 模板预检与提交

- [ ] **写红测** 同一文件加入以下用例并参数化覆盖 xlsx、csv、混合已知和未知券、空列、重复键、过期和并发双提交。两种格式共用表头，CSV 用 `table` 分流，xlsx 用同名工作表，说明单独置于说明页或下载提示，示例不得变成数据行。

```python
def test_unknown_blocks_whole_csv(golden_db, tmp_path):
    from backend.app.services.wind_template_importer import validate_wind_template
    path = tmp_path / 'wind.csv'
    path.write_text('table,bond_code,trade_date,fetch_status,avg_clean_price,face_volume_wan,amount_wan,outstanding_wan\n'
                    'historical_outstanding,240531.SH,2025-01-02,,,,,123\n'
                    'wind_interbank_daily,999999.IB,2026-01-05,NO_TRADE,,,,\n', encoding='utf-8')
    with closing(open_connection(golden_db)) as db:
        preview = validate_wind_template(db, path, 'csv')
        assert preview.blocked_unknown_bonds == ['999999.IB']
        assert not preview.can_commit and not preview.preview_token
        assert db.total_changes == 0
```

- [ ] **红灯** `python -m pytest tests/backend/test_import_engine_and_template.py -k 'template or whole_csv' -q` 预期缺 `wind_template_importer`。
- [ ] **预检** 新建 `backend/app/services/wind_template_importer.py`。按本任务第 1 节的三个签名实现。检查压缩展开体量、工作表白名单、日期、IB 市场、有限数值、三空规则、`OK` 至少一项有效、余额必填且非负。拒绝公式，重复同值跳过、异值冲突阻断；返回按表统计和 `sheet/row/column/reason`，完整返回未知券集合。与 `backend/app/services/package_io.py` 分离，保持数据包原有可新增主档规则。
- [ ] **提交与失效** 受锁保护的内存缓存按工作库绑定 `secrets.token_hex(32)`，仅缓存通过预检的规范行，TTL 900 秒；同一导入抽屉重新校验前先使旧令牌失效。进程重启需重新预检，换取无需保存用户文件。提交时原子领取令牌，写事务内复核所有券仍存在，再经 `write_batch` 仅补空缺并以 `Wind Template` 升级近似。假时钟到第 900 秒、预检后删券、跨库使用、重复提交均应零新增。成功后发送相同写后通知。
- [ ] **绿灯与提交** `python -m pytest tests/backend/test_import_engine_and_template.py tests/backend/test_package_io.py -q` 全绿。`git add backend/app/services/wind_template_importer.py tests/backend/test_import_engine_and_template.py && git commit -m 'feat: validate Wind-only templates before atomic backfill'`

---

### Task 2.5 · FastAPI `/api/import/*` 与 `/api/settings/dm|wind` 路由挂载

- **任务定位**：`施工清单` ｜ **前置依赖**：`Task 2.4`
- **对应 Spec**：`G3(R3.1~R3.4)`、`G5(R5.1/R5.2)`

#### 1. 精确文件与核心路由清单
- **挂载点**：在 Plan 1 `backend/app/main.py::create_app`注册以下两个路由模块，**100% 复用 `backend/app/security.py::LocalSecurityMiddleware`（`X-Local-Token` + `ALLOWED_ORIGINS_REGEX`）**：
- `backend/app/routers/import_router.py`（前缀 `/api/import`）：
  - `POST /api/import/search/issuers` → 按关键词搜 DM 发行人
  - `POST /api/import/search/bonds` → 按确认的发行人全称和主体编号查流通中债券，或批量粘贴解析（返回 `matched` / `ambiguous` / `unrecognized` + 本地覆盖区间）
  - `POST /api/import/plans/estimate` → 执行前体量/耗时/风险预估（纯只读）
  - `GET  /api/import/plans/active` → 查询当前活跃方案与逐券状态（驱动单活横幅与侧栏状态点）
  - `POST /api/import/plans` → 创建并启动方案（单活锁冲突返回 `409 Conflict`）
  - `GET  /api/import/plans/{plan_id}` → 桌面每秒读取一次方案快照，静态 `/active` 路由先注册
  - `GET  /api/import/plans/{plan_id}/events` → SSE 实时进度与日志流（`text/event-stream`）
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
  - `GET  /api/settings/wind/status` → 默认返回最近检测摘要，`?probe=true` 主动探测当前 OS Wind 驱动状态（`win_com` / `mac_applescript` / `none` 及诊断提示）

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


#### 4. Task 2.5 施工清单与验收标准 / 测试要点

**接口** 继续使用本任务第 1 节全部路由。前端以 `GET /api/import/plans/{plan_id}` 每 1 秒读取快照，服务端同时保留 SSE。`GET /api/import/plans/active` 无活跃任务返回 JSON `null`，终态仍可按 ID 查询。快照含 `plan_id/status/total_bonds/completed_bonds/failed_bonds/skipped_bonds/items`，每项含 `bond_code/action_type/status/error_message`，附当前券、Wind 批次、脱敏日志和已提交变更范围。SSE 与轮询读取同一状态，不通过查询串传令牌。

- [ ] **写红测** 新建 `tests/backend/test_api_import.py`。复用真实 `client/auth/app` 夹具，不替换安全中间件。先验证正确令牌能访问，防止仅因未注册路由也被中间件拒绝而误判通过。

```python
def test_active_and_delete_preflight(client, auth):
    path = '/api/import/plans/active'
    assert client.get(path).status_code == 403
    assert client.get(path, headers={**auth, 'Origin':'https://invalid.example'}).status_code == 403
    response = client.get(path, headers=auth)
    assert response.status_code == 200 and response.json() is None
    preflight = client.options('/api/settings/dm/session', headers={
        'Origin': auth['Origin'], 'Access-Control-Request-Method': 'DELETE',
        'Access-Control-Request-Headers': 'X-Local-Token'})
    assert preflight.status_code == 200
    assert 'DELETE' in preflight.headers['access-control-allow-methods']
```

- [ ] **红灯** `python -m pytest tests/backend/test_api_import.py -k active_and_delete_preflight -q` 预期已鉴权请求 `404`，只挂路由时预检仍为 `400`。
- [ ] **挂载和生命周期** 修改 `backend/app/main.py:46–80` 的 `create_app`，新增 `backend/app/routers/import_router.py`、`backend/app/routers/settings_sources.py`。复用 `LocalSecurityMiddleware`、`ALLOWED_ORIGIN_PATTERN` 和 `backend/app/dependencies.py::database`；合法预检放行，现有非浏览器携令牌无 Origin 行为保持。`create_app` 内创建每应用独立引擎和测试可换的 `app.state` 服务，lifespan 启动恢复一次，退出停止派工、等待安全边界并清理资源，保留原 `on_shutdown`。注册静态 `/plans/active` 早于 `/{plan_id}`。

```python
# 原 CORSMiddleware 的 allow_methods 参数
allow_methods=['GET', 'POST', 'DELETE', 'OPTIONS'],
# 两个模块各自的 APIRouter 已包含完整前缀
app.include_router(import_router.router)
app.include_router(settings_sources.router)
```

- [ ] **落实输入与错误** 在两个路由文件声明请求模型。发行人传 `keyword/limit`，选券传 `issuer_full_name + com_uni_code` 或 `tokens` 二选一，返回本地覆盖区间和候选；预估和创建共用 Task 2.4 输入，拒绝空名单、反向日期和未确认候选。只有创建接口启动 worker。冲突 `409` 含活跃 `plan_id`，未知方案 `404`，输入错误 `422`。模板验证接收 multipart `file`，限量写临时文件后 `finally` 清理；提交仅接受 `preview_token`。曲线同步调用 Task 2.1，再事务写入并返回新增数，不探测 Wind，不启用三期云同步。SSE 断线清理订阅，客户端以轮询恢复，避免长连接占有请求数据库连接。
- [ ] **安全回归** 同一测试文件新增下例。`python -m pytest tests/backend/test_api_import.py -k secret -q` 先确认错误响应可能回显输入，再对凭证路由单独裁剪校验错误。保存时 `SecretStr` 仅在调用凭证服务时解包；状态和日志均仅用白名单。人工验证与自动窗口复用同一任务，删除同时清凭证和会话，避免旧会话回写。

```python
def test_bad_credentials_do_not_echo_secret(client, auth):
    secret = 'invalid-local-only'
    result = client.post('/api/settings/dm/credentials', headers=auth,
                         json={'username':'unit', 'password':{'unexpected':secret}})
    assert result.status_code == 422
    assert secret not in result.text
```

- [ ] **验证写后可见** 参考 `backend/app/routers/packages.py:81–82`，逐券、模板、曲线事务提交成功后清 `app.state.meta_cache` 并调用 `invalidate_basket_cache(app.state.db_path)`，发布受影响券与表。用事件栅栏让假采集停在外部 I/O，预热后计时 `client.post('/api/observatory/basket/query', headers=auth, json={'search':'232680045.IB'})`，断言 `200` 且 `< 0.2s`，再释放栅栏；验证提交前无新行、提交后列表和明细数量更新、回滚不通知。根据 UI 专项规范 §5，后台变更不能改动已应用日期、当前券、工作表或待勾选名单。轮询成本换取断线后简单恢复，终态必须停止轮询。
- [ ] **绿灯** `python -m pytest tests/backend/test_api_import.py tests/backend/test_api_security.py tests/backend/test_api_observatory.py -q` 全绿，含 SSE 首帧与轮询一致、凭证脱敏、409、模板完整 HTTP 链路及曲线无 Wind 链路。压力用例有独立前置时，按原脚本准备样本后单列结果。
- [ ] **提交** `git add backend/app/main.py backend/app/routers/import_router.py backend/app/routers/settings_sources.py tests/backend/test_api_import.py && git commit -m 'feat: expose authenticated import and source settings endpoints'`

---

### Task 2.6 · 桌面数据导入与跨页联动

**依赖**　Task 2.5 的路由及错误契约。以下新增组件路径相对 `site/app/src/`。向导共用 `pages/import/importState.js` 的纯函数与 `pages/ImportPage.jsx` 的 reducer，任务观察放在桌面壳，切页不销毁。测试分别写入 `site/app/tests/import-wizard.test.mjs` 和 `tests/e2e/phase2-ingestion.spec.mjs`。

**复用清单**　直接使用 `components/ui/DataTable.jsx` 的 `freezeFields`、`components/ui/Pager.jsx`、`content/shared/workbook/workbookModel.js`、`pages/dataset/BondFieldView.jsx` 与 `styles/themes.css`。候选与已加入参考 `content/shared/observatory/BondPicker.jsx`，采集名单独立于分析篮和工作簿。`site/app/controls-reference.html` 只作控件参照，不进云端或新增主导航。

#### 2.6.1 桌面入口与请求边界

- [ ] 先写 `import-wizard.test.mjs`。用假 fetch 记录请求。未接入前运行 `node --test site/app/tests/import-wizard.test.mjs` 应报缺少方法。将下例加入同一文件，后续各节先追加对应失败断言，再实现并重跑该命令。

```js
import test from 'node:test';
import assert from 'node:assert/strict';
import {canStart} from '../src/pages/import/importState.js';

test('only a current estimate may start a plan', () => {
  const ready = {active:null, checked:true, busy:false, revision:2,
    estimate:{revision:2, counts:{FULL:1, INCREMENTAL:0, WIND_GAP_ONLY:0, SKIP:1}}};
  assert.equal(canStart(ready), true);
  for (const patch of [{active:{status:'PAUSED_USER'}}, {revision:3},
                       {checked:false}, {busy:true}, {estimate:null}]) {
    assert.equal(canStart({...ready, ...patch}), false);
  }
});
```

- [ ] 在 `shell/DesktopShell.jsx` 替换内联占位，新增 `pages/ImportPage.jsx`。保留四项导航与数据包入口，`extraNavSlot` 默认空。新增 `pages/import/importState.js`，步骤条只显示当前位置，回退保留输入，禁止直接跳到执行。
- [ ] 修改 `adapters/localApiAdapter.js`。复用 `request`、`download` 和现有 IPC 配置，抛错保留 HTTP `status`、结构化 `detail` 和可展示文案。读操作透传 `{signal}`，不得序列化进请求体。保持五个公共方法及云入口不变。

| 桌面方法 | 对应 Task 2.5 路径与参数 | 结果与消费方 |
|---|---|---|
| `searchDmIssuers(body, options)`、`searchDmBonds(body, options)` | POST `/api/import/search/issuers`、`/api/import/search/bonds` | 发行人候选及三组识别结果供步骤一 |
| `estimateImportPlan(body, options)`、`createImportPlan(body)` | POST `/api/import/plans/estimate`、`/api/import/plans` | 同一批已确认参数，分别返回预估与方案快照 |
| `getActiveImportPlan(options)`、`getImportPlan(id, options)` | GET `/api/import/plans/active`、`/api/import/plans/{plan_id}` | 前者可为 null，后者含终态 |
| `controlImportPlan(id, action)` | POST `/api/import/plans/{plan_id}/{action}` | 仅允许 pause、resume、retry-failed、abandon，随后取新快照 |
| `downloadWindTemplate(format)`、`validateWindTemplate(file, options)`、`commitWindTemplate(token)` | `/api/import/wind-template/` 下 GET download、POST validate、POST commit | `format` 查询参数、FormData 的 `file`、JSON 的 `preview_token`，依次返回 blob 包装、预览、写入计数 |
| `getDmStatus()`、`saveAndTestDmCredentials(body)`、`launchDmAuthBrowser()`、`clearDmSession()` | `/api/settings/dm/` 下 GET status、POST credentials、POST auth-browser、DELETE session | 仅提交时发送 username、password，状态只返回摘要 |
| `getWindStatus({probe=false}={})`、`syncChinaBondCurves()` | GET `/api/settings/wind/status`、POST `/api/import/curves/sync` | 驱动诊断、曲线变更数 |

- [ ] 验证全部请求附带本机令牌，URL 中无令牌，409 可分辨，取消请求无错误横幅。`npm --prefix site/app run build:cloud` 应不含上述桌面路由。

#### 2.6.2 从发行人或粘贴文本找券

- [ ] 新增 `pages/import/Step1BondSelector.jsx`。先测空输入、较早搜索晚返回、同名两券、未知简称和重复代码。期望旧响应丢弃、重名未选择前不能应用。
- [ ] 发行人输入去空白后延迟 300 ms 发送 `{keyword,limit:20}`，确认全称后按 `{issuer_full_name, com_uni_code}` 查询 DM 流通中债券。粘贴按换行、空格及中英文逗号拆分，点击「解析」才发 `{tokens}`。切来源清旧候选并中止在途请求，保留已加入名单。
- [ ] 分列 `matched`、`ambiguous`、`unrecognized`。重名列代码、全称、市场、到期日，逐条选定或明确排除。未识别可更正重查或排除。统一代码后去重，保留首次顺序；显示排除转债与 ABS 的原因。验证无任何预估、创建或采集请求。

#### 2.6.3 应用采集名单

- [ ] 新增 `pages/import/ImportBondLists.jsx`。用 51 个候选、50 个每页、虚拟渲染少于一页的夹具，先断言全选首屏仍选 50，跨页再移入 1 只后右栏全选 51 只。
- [ ] 复用专项 §3 的双栏语义。左栏按成交量、成交天数、剩余期限排序，按节点日、期限和存续状态筛选，列出本地覆盖。右栏按代码去重。清空勾选保留成员，移出才改变名单。左右勾选与看板分析篮各自独立。
- [ ] 「应用名单并设置周期」复制右栏已确认的 `bond_metas`，空名单、未处理歧义或活跃方案阻止前进。验证应用只改变本地状态，勾选与应用产生的明细、预估、写入请求均为 0。

#### 2.6.4 周期、通道和补缺

- [ ] 新增 `pages/import/Step2ChannelConfig.jsx`。先测非法日期、倒置日期、无 Wind、通道切换和历史补缺关闭。错误时保留草稿且预估请求为 0。
- [ ] 支持近一年、近三年、存续全周期与自定义日期。将有效日期规范成 `YYYY-MM-DD`，后端按每券市场和存续期裁剪。展示实际起止日。无可用日历时提示范围，禁止把未知日期视为休市。
- [ ] 互斥单选 `DM_WIND` 和 `DM_ONLY`。无 Wind 时提示原因并选择仅 DM，说明存量近似与日后补齐。仅 DM 强制 `backfill_wind_gaps=false` 并禁用开关。切回完整模式时恢复开关可用，默认保持未勾选，避免自动扩大历史采集范围。完整模式下关闭开关仅跟随新增 DM 日期，开启后另扫历史量价和存量缺口。
- [ ] 验证点击「生成预估」只发一次 `{bond_metas,date_start,date_end,channel_mode,backfill_wind_gaps}`。名单、日期、通道或开关变化均递增 `revision` 并废弃旧预估。

#### 2.6.5 预估与确认执行

- [ ] 新增 `pages/import/Step3EstimateConfirm.jsx`。先模拟三券预估晚于两券预估返回、全跳过、移除最后一只、连续双击。断言只接受最新响应且最多创建一次。
- [ ] 展示四类计数、预计行数、字节、耗时、风险级别与逐券日期段、通道、原因。预估依赖服务端返回，前端不另算风险。移出一只同步更新名单并重新预估；空名单回步骤一。请求失败保留输入，仅允许重算或返回。

```js
export function canStart({checked, active, busy, estimate, revision}) {
  if (!checked || active || busy || estimate?.revision !== revision) return false;
  const {FULL, INCREMENTAL, WIND_GAP_ONLY} = estimate.counts;
  return FULL + INCREMENTAL + WIND_GAP_ONLY > 0;
}
```

- [ ] `checked` 仅表示已成功核对 active。预估响应关联请求发出时的本地版本和序号。确认框重列有效券数、通道、周期及预警，取消无写入。确认时同步锁定提交并用预估对应的原参数创建方案，服务端重新核对缺口。409 重新读 active，超时先查状态，禁止自动重发创建。成功后凭返回 ID 进入步骤四。

#### 2.6.6 后台状态、暂停和恢复

- [ ] 新增 `shell/useImportPlan.js`、`pages/import/ActivePlanBanner.jsx`、`pages/import/Step4ExecutionPanel.jsx`。先用假计时器测慢响应、切页、断网、重连和终态。桌面启动先取 active，未知或错误时禁用新建并提供重查。已知 ID 按 ID 读到终态，避免 active 变空时漏掉最后一券。
- [ ] 每次请求结束后间隔 1 秒再请求，最多一个在途。换方案或壳卸载时取消定时器和请求，迟到结果按 ID 和序号丢弃。切到工作簿仍观察进度。掉线保留最后快照并标注连接中断，恢复后先核对 ID。服务端 SSE 保留，桌面不另开订阅。

| 服务端状态 | 可执行动作 | 通过条件 |
|---|---|---|
| RUNNING | 暂停并保留断点、确认放弃 | 当前券、批次、完成、跳过、失败分开计数。请求暂停后显示等待，不提前改状态 |
| PAUSED_CAPTCHA | 打开独立窗口验证、验证完成后继续、确认放弃 | 验证由本人操作，打开窗口不等于恢复成功 |
| PAUSED_USER | 有待办时继续，批末有失败时仅重试失败项，或确认放弃 | 显示错误券码和原因，DONE 券不重跑 |
| COMPLETED 或 ABANDONED | 查看结果、新建方案 | 停止轮询、刷新尾批。放弃只取消剩余工作，已提交数据保留 |

- [ ] 活跃时侧栏状态点与导入页横幅共用快照，禁用新建。进度表固定表头和代码，日志脱敏限长。放弃确认写明已入库与剩余数，取消不发请求。验证 5 只完成 2 只后重启仅处理剩余 3 只。

#### 2.6.7 Wind 专用模板

- [ ] 新增 `components/WindTemplateDrawer.jsx`，参照 `components/PackageTransferDrawer.jsx` 的请求序号、焦点和提交锁。先测文件 A 通过、换 B 后 A 晚到、B 含未知券、关闭重开与 900 秒过期。
- [ ] 两种格式分别下载，选文件后点击预检。按表显示行数、跳过、可升级近似数及错误位置。完整列出未收录代码。换文件、重检、失败或关闭立即清除旧凭据。仅当前预览 `can_commit=true` 且 token 有效才可确认，提交中禁换文件和关闭。
- [ ] 验证未知券混合文件写入 0 行。合法文件提交后展示实写与跳过数，已有精确存量、OK 和 NO_TRADE 保持不变。过期、重复提交和预检后删券均要求重检。

#### 2.6.8 设置与曲线

- [ ] 修改 `pages/SettingsPage.jsx`，新增 `components/CurveSyncActions.jsx` 供导入页共用。先测无 Wind、需人工验证、清除取消、官网失败和禁用云同步。
- [ ] 账号只回显脱敏摘要，保存测试后清密码输入。`requires_manual_auth` 展示人工入口，返回后复查会话。清除前明确删除本机凭证与会话，确认后 DELETE 并刷新。Wind 卡展示驱动、检测时间、权限指引与重试。
- [ ] 官网更新中债曲线可单独执行，失败保留旧覆盖范围，成功展示真实新增数。云端同步标「三期开放」并禁用。无 Wind 时官网调用 1 次，云同步 0 次，普通桌面无管理员 DOM。

- [ ] 在原有主题、本地库、12 表统计及数据包入口旁增加数据源卡。初次进入只读本地状态，主动连接测试才打开外部资源。`getWindStatus()` 默认只读取检测摘要，显式「重新检测」传 `{probe:true}` 对应 `?probe=true` 才执行驱动探测。未安装、无授权、需人工验证、连接失败分开呈现。`DM_ONLY` 采集不启动 Excel，不因未装 Wind 阻止 DM。
- [ ] 在 `backend/app/routers/import_router.py`、`backend/app/routers/settings_sources.py` 与 `adapters/localApiAdapter.js` 约定错误 `detail={code,source,message,retryable,bond_code,stage}`。不适用券码为 null，409 另附 `plan_id`。保留 HTTP 状态及一期字符串 detail 兼容；禁止将原始请求、外部响应、账号或会话直接展示在错误中。

#### 2.6.9 写后刷新

- [ ] 修改 `shell/DesktopShell.jsx`、`pages/DatasetBrowserPage.jsx`、`content/dashboard/DashboardContent.jsx`。先测用户已应用 A 的估值、改勾 B 未应用时，后台先写 B 再写 A。B 提交不能读取 B 明细，A 提交只刷新当前组合。
- [ ] 让 Task 2.5 的快照在每个 DONE 项返回从断点提取的 `changed_tables`。以 `(plan_id,bond_code)` 比较两次快照中新增的 DONE 集合，合并一个轮询周期的变化，终态也处理。模板与曲线成功时直接传回受影响券码和表名。无需为无变化快照查询全库。
- [ ] 扩展 `onDataChanged` 触发侧栏、目录、设置摘要与受影响的当前工作表刷新。后台页面标记待刷新，切回看板重取元数据与分析结果，保持篮子和日期。保留当前券、工作表、页码与独立草稿；旧请求按序号作废。验证回滚不刷新、连续两次同一快照不重复查、最后一券无需切页可见。

- [ ] 壳层 `onDataChanged({plan_id,bond_codes,changed_tables})` 保留一期无参调用兼容。仅在事务有实际写入后清 `app.state.meta_cache`、调用 `invalidate_basket_cache(db_path)`。目录、表边界、导出范围和看板各按影响范围更新。`getExportScope` 只在抽屉打开且筛选或数据版本改变时调用，`getTableBounds` 结果以券码、表和版本匹配后才接收。公共曲线提交不得重置单券工作簿。不通过修改组件 key 重挂载。
- [ ] 在 `tests/e2e/phase2-ingestion.spec.mjs` 模拟两次同内容快照、回滚与终态尾批。先测未应用 B 时 B 明细请求为 0，再测 A 表真实变更后仅重读当前组合一次。任务轮询允许持续，导出范围和明细请求不能随每秒轮询重复。用同一屏幕验证 `mixed` → `exact` 且仍缺量价日时只消除近似提示。

#### 2.6.10 双主题与桌面验收

- [ ] 改 `styles/themes.css` 与 `styles/app.css`，复用专项 §3～4 的语义变量、按钮层级、表头、焦点与抽屉规则。用真实共享样式补齐控件参照页中的进度、锁定和验证状态。双主题在 1280×800 和 960×720 检查窄窗滚动、长券名、错误行定位、键盘关闭和焦点返回。
- [ ] E2E 使用一期隔离启动配置，以 Playwright 路由夹具注入外部数据源结果。先在占位入口确认下列场景失败，再接入向导，最后用真实本地 HTTP 与假 Provider 联调，避免用前端拦截结果证明后端已写库。

1. `test_active_plan_banner_locks_new_plan_creation()`：mock 存在 `PAUSED_CAPTCHA` 方案，断言顶部横幅可见、“过验证并续跑”与“放弃方案”按钮可用、新建方案提交按钮禁用。
  2. `test_step1_ambiguous_bond_requires_manual_resolution()`：粘贴含重名简称与无效代码文本，断言重名项渲染候选点选控件、未识别项标红且不进入提交清单。
  3. `test_step2_mutual_exclusive_channel_and_backfill_toggle()`：切换 `DM_WIND` ↔ `DM_ONLY` 互斥生效；勾选 `backfill_wind_gaps` 正确透传至 `estimateImportPlan` 入参。
  4. `test_step3_remove_bond_recalculates_estimate()`：在预估页点击移出 1 只券，断言触发重算并实时更新券数与预估耗时。
  5. `test_wind_template_drawer_disables_commit_on_unknown_bonds()`：上传含未收录券响应，断言展示未收录代码清单且“确认入库”按钮 `disabled === true`。
  6. `test_settings_dm_credentials_form_and_public_infra_two_tier_buttons()`：验证设置页 DM 账号密码表单提交 `POST /api/settings/dm/credentials`（遇 `requires_manual_auth` 时呈现独立浏览器过验证入口）；验证公共基础设施卡同时区分主操作「从云端同步日历与基准曲线」（阶段二禁用占位）与次操作「从官网更新中债曲线」（阶段二可用并调用 `POST /api/import/curves/sync`，无 Wind 环境亦可触发）。
  7. `test_phase2_dual_theme_and_zero_t4_artifacts()`：切换 `claude-paper` ↔ `codex-crisp` 验证导入页与设置页全组件走 CSS 变量，静态扫描构建产物零 `.sim-bar` / `.tier-legend` / `alert(` / 管理员元素。

- [ ] 从仓库根执行以下命令。要求用例全部通过，双构建成功，两次扫描均无命中（`rg` 返回 1 表示未命中，返回 2 表示检查失败）。实机另取原生窗口截图及数据库前后差异，记录同一 SHA。

```bash
node --test site/app/tests/import-wizard.test.mjs
npm --prefix site/app test
(cd site/app && npx playwright test --config=playwright.config.mjs phase2-ingestion)
npm --prefix site/app run build:local
npm --prefix site/app run build:cloud
rg -l 'sim-bar|tier-legend|alert\(|云端发布控制台' site/app/dist-local
rg -l '/api/import/|/api/settings/dm|/api/settings/wind|X-Local-Token' site/app/dist-cloud
```

- [ ] 分别检查入口与向导、补数与设置、跨页联动的差异。只暂存本任务文件，按组提交 `feat: guide local collection and resume active plans`、`feat: validate Wind templates and configure sources`、`test: verify background refresh and dual-theme ingestion`。不得带入临时库、账号或本机截图。

#### 2.6 验收记录

- [ ] 将 2.6.2～2.6.5 的请求计数及重名样例归入 P2-AC-01，2.6.4 的降级结果归入 02～03，2.6.6 的中断与冲突记录归入 04～05，2.6.7 两种文件的预检与实写对照归入 06。
- [ ] 07 同时检查 2.6.1、2.6.8～2.6.10。提供双主题长表中段、横向滚动、锁定横幅和写后工作簿的截图，附实际请求计数。未应用 B 时新增 B 的明细请求必须为 0，后台写入 A 后保持工作表和已应用区间。缺少任一项不得将 07 记为通过。

## 4. 阶段二收官验收矩阵（对照 Spec §4 标志 1～3）

按总纲 §4 分平台执行七项验收。本轮按 macOS 适用范围逐项判定，AC-02 单列 macOS 与 Windows，Windows COM 部分记为「后置」，不计入 Mac 通过率。Windows 专项在 Mac 整体开发完成后由负责人统一补测和修复，双端通过须另行确认。

| 验收项 ID | 挂钩 Spec §4 收官标志 & 需求 | 映射任务 | 可执行验证步骤 | 通过标准（PASS 判据） |
| :--- | :--- | :---: | :--- | :--- |
| **P2-AC-01** | **标志 1** · 原生无感登录与真实采集全链路（`R3.1`, `R3.3`, `R2.3`, `R5.1`） | `2.1`, `2.2`, `2.4`, `2.5`, `2.6` | 在设置页填写 DM 账号密码并点击“保存并测试连接”（无头 CDP 静默登录，不弹浏览器窗口），经“发行人搜索 + 批量粘贴（含重名项）”选券 → Step 3 移出 1 只重算 → 采集至 `COMPLETED` → 切至分析看板与数据集浏览器检视，并点击次操作「从官网更新中债曲线」。 | 全链路零报错；日常登录零弹窗且凭证加密落盘；9 表按源分表准确落库；看板走势/逐笔/筹码与数据集浏览器 9 表分 Tab 立即可查；中债基准曲线同步成功。 |
| **P2-AC-02** | **标志 2** · Wind 分平台实机自动驱动（Windows 后置）与口径一致（`R3.2`） | `2.3`, `2.4`, `2.5` | 在装有 Excel + Wind 的 Windows（同时打开日常办公 Excel）与 macOS 实机分别执行 `DM_WIND` 采集，并核对 `b_dq_amount` 入库 `amount_wan` 换算值。 | 双端均成功落库银行间日量价与精确存量，`b_dq_amount` 元→万元（÷10000）换算误差 = `0`；Win 日常 Excel 零干扰且退出后僵尸 `EXCEL.EXE` 数 = `0`；Mac 授权提示清晰、`b_*` 20行/批 3秒稳定、入库 `#N/A` 数 = `0`。 |
| **P2-AC-03** | **标志 2** · 无 Wind 降级、纯 DM 更新中债曲线与事后补齐闭环（`R3.2`, `R2.3`, `R5.1`） | `2.1`, `2.3`, `2.4`, `2.6` | ① 在无 Wind 环境用 `DM_ONLY` 拉取含无成交日样本区间并点击次操作「从官网更新中债曲线」，核对 `is_approx=1` 与看板口径提示；② 切至有 Wind 勾选 `backfill_wind_gaps` 重跑；③ 同参数再预估一次。 | ① 降级零报错、中债曲线独立更新成功且看板提示准确；② `is_approx` 由 `1 → 0`，无成交日写 `NO_TRADE` 且三数值列 `NULL`，看板停止报警；③ 第三次预估待补 Wind 日数 = `0`（`OK`/`NO_TRADE` 100% 跳过）。 |
| **P2-AC-04** | **标志 3** · DM 风控暂停、可见浏览器人工接管与断网续传（`R3.3`） | `2.2`, `2.4`, `2.5`, `2.6` | 5 只券方案跑完 2 只后触发 DM 401/验证码，确认无头静默刷新失败后自动转 `PAUSED_CAPTCHA` 并弹出同一 `--user-data-dir` 的可见独立 Chrome 窗口过验证后一键续跑；另测运行中途断网并强关软件，重启后点击续传。 | 遇风控立即转 `PAUSED_CAPTCHA`，前 2 只已入库不丢，日常浏览器零污染；过验证后从第 3 只无缝续跑至 `COMPLETED`；断网重启后顶部横幅准确恢复断点，重复脏行数 = `0`。 |
| **P2-AC-05** | **标志 3** · 单活任务锁防并发（`R3.3`） | `2.4`, `2.5`, `2.6` | 制造 `PAUSED_USER` 或 `PAUSED_CAPTCHA` 活跃方案，分别通过前端向导与直接 HTTP 调用 `POST /api/import/plans`；随后点击“放弃方案”再新建。 | 锁未释放前前端禁用新建、后端返回 `409 Conflict`（100% 拦截）；放弃转 `ABANDONED` 后立即解锁可正常新建。 |
| **P2-AC-06** | **标志 3** · Wind 缺口模板补数拦截与入库（`R3.4`） | `2.4`, `2.5`, `2.6` | 下载标准 `.xlsx`/`.csv` 模板：① 混入 1 只本地未收录代码上传校验；② 移除未知代码保留缺失日与重复日再次校验并提交。 | ① `can_commit=false` 100% 拦截、列出未收录代码、库零变更；② 重复行跳过、缺失日准确入库且升级覆盖对应 `is_approx=1` 行。 |
| **P2-AC-07** | 线稿置信度与 T4 清理核验（`R1.2`） | `2.6` | 在 `claude-paper` / `codex-crisp` 双皮肤下核验导入页与设置页（含公共基础设施双按钮分层），并执行构建产物静态审计。 | 全部 T1 强约束 100% 命中；生产产物零 `.sim-bar` / `.tier-legend` / `alert()` / T3 假数据 / 管理员元素。 |

**七项验收补充证据**　01 附新券首次采集、历史中间缺日、删除后重采及完整重跑的逐表差异。02～03 附同券不同日期的 `approx → mixed → exact` 与量价缺口独立变化。04～05 附五券续传请求名单、重复恢复、单活冲突与提交后通知失败记录。06 附预检后删券、过期或重复提交时的零写入证据。07 同时复跑 `tests/e2e/phase1-final-hardening.spec.mjs`、`phase1-export-scope.spec.mjs`、`dataset-sidebar-count-refresh.spec.mjs` 和独立压力套件。假源回归与真实账号、Excel/Wind 实机结果分栏记录。

### 4.1 打包与收官施工清单

**接口** 输入为 Task 2.1–2.6 已通过的同一提交、当前平台 Rust host triple 和隔离工作库，输出为原生 sidecar、桌面包、七项矩阵逐项证据。先跑离线检查，实机结果单列；本文不要求计划编写者登录或发起外部请求。

- [ ] **写红测** 新建 `tests/backend/test_phase2_bundle.py`，检查冻结清单与权限源。另在 `tests/backend/test_sidecar_lifecycle.py::test_sidecar_dynamic_port_health_and_graceful_shutdown` 已有启动与关停之间，使用同一动态端口和令牌请求 `/api/import/plans/active`、`/api/settings/dm/status`，期望 `200` 且不拉起浏览器。该测试不得连接外部服务。

```python
import ast
import plistlib
from pathlib import Path

def test_provider_hook_and_usage_description():
    root = Path(__file__).resolve().parents[2]
    hook = (root / 'backend/pyinstaller_hooks/hook-workflow.py').read_text(encoding='utf-8')
    names = {n.value for n in ast.walk(ast.parse(hook)) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert {'workflow.curve_chinabond', 'workflow.vendor.dm_history_mcp.client',
            'workflow.wind_source', 'workflow.exercise_balance', 'workflow.normalize'} <= names
    assert plistlib.loads((root / 'src-tauri/Info.plist').read_bytes())['NSAppleEventsUsageDescription'].strip()
```

- [ ] **红灯** `python -m pytest tests/backend/test_phase2_bundle.py -q` 应报钩子仅含原两项。静态检查只能证明声明存在，下一步必须用冻结产物复验。
- [ ] **补齐依赖** 修改 `backend/pyinstaller_hooks/hook-workflow.py:4–5` 显式列出上例以及 `workflow.dm_source`、`workflow.vendor.dm_history_mcp.collector`、`workflow.vendor.dm_history_mcp.valuation`、`workflow.vendor.dm_history_mcp.browser_bootstrap`、`workflow.vendor.wind_excel_fetch.excel`，保留 `workflow/term_portions.json`。在 `backend/bond_observatory_sidecar.spec:45–69` 加 `websocket`、`httpx`、Unix 加密后端和平台条件模块，Windows 才加 `pythoncom/pywintypes/win32com.client`。现有 `requirements.txt` 已有条件 `pywin32`、`python-multipart` 与 `openpyxl`；保留旧测试工具，生产包排除浏览器自动化库与 `keyring`。精确列举模块增加维护成本，可防止将旧 CLI、凭证或整个数据目录带入产物。保留五份 `backend/resources` 资源、`src-tauri/tauri.conf.json` 的 `externalBin` 与 `beforeBuildCommand`，沿用 `src-tauri/tauri.windows.conf.json`。
- [ ] **绿灯及构建** 当前在 macOS 执行，Windows 后置。两个平台分别构建，改 triple 不能替代原生构建。命令按仓根 POSIX shell 表示，Windows 用已激活虚拟环境和 Git Bash。

```bash
python -m pytest tests/backend/test_phase2_bundle.py -q
python scripts/build_golden_fixture.py --verify-only
python -m PyInstaller --noconfirm --clean --distpath src-tauri/binaries --workpath .tmp/pyinstaller backend/bond_observatory_sidecar.spec
export BOND_OBS_SIDECAR_BIN="$(python -c 'import os,subprocess,pathlib; t=next(s.split()[1] for s in subprocess.check_output(["rustc","-vV"],text=True).splitlines() if s.startswith("host:")); print((pathlib.Path("src-tauri/binaries")/("bond-observatory-sidecar-"+t+(".exe" if os.name=="nt" else ""))).resolve())')"
python -m pytest tests/backend/test_sidecar_lifecycle.py -q -rs
npm --prefix site/app run build:cloud
cargo tauri build
```

  预期各命令退出 0，冻结程序测试零跳过、三轮启动关停无残留，`site/app/dist-local` 和 `site/app/dist-cloud` 独立。`beforeBuildCommand` 自动执行本地构建。检查云产物不含本地导入、凭证或管理入口；若旧扫描器有文件白名单，仅精确增加新桌面文件，云产物断言不得放宽。
- [ ] **macOS 签名后再封装。** 使用 `scripts/sign_macos_bundle.sh`，保留嵌套 Sidecar 身份。`--deep` 仅用于校验。签名后重新生成 DMG，不能把签名前的镜像作为交付。以下命令在仓根的 Bash 中运行，生成全新的候选目录，不覆盖一期安装包。

```bash
set -euo pipefail
app='src-tauri/target/release/bundle/macos/Bond Observatory.app'
bash scripts/sign_macos_bundle.sh "$app"
codesign --verify --deep --strict --verbose=2 "$app"
mkdir -p .tmp
out=$(mktemp -d "$PWD/.tmp/phase2-release.XXXXXX")
mkdir "$out/stage" "$out/mnt"
ditto "$app" "$out/stage/Bond Observatory.app"
ln -s /Applications "$out/stage/Applications"
hdiutil create -srcfolder "$out/stage" -format UDZO -volname 'Bond Observatory' "$out/Bond Observatory.dmg"
hdiutil verify "$out/Bond Observatory.dmg"
hdiutil attach -readonly -nobrowse -noautoopen -mountpoint "$out/mnt" "$out/Bond Observatory.dmg"
trap 'hdiutil detach "$out/mnt"' EXIT
mounted="$out/mnt/Bond Observatory.app"
codesign --verify --deep --strict --verbose=2 "$mounted"
for name in bond-observatory bond-observatory-sidecar; do
  cmp "$app/Contents/MacOS/$name" "$mounted/Contents/MacOS/$name"
done
shasum -a 256 "$out/Bond Observatory.dmg"
```

- [ ] **核验成包权限** macOS 执行 `plutil -extract NSAppleEventsUsageDescription raw 'src-tauri/target/release/bundle/macos/Bond Observatory.app/Contents/Info.plist'`，须输出用途说明；执行 `python scripts/desktop_app_smoke.py --count 3` 应无残留端口及锁库。Windows 单列无 Python 净机安装、动态端口、关窗后自建 Excel 退出、既有工作簿不变。源 plist 与模拟 COM 不能代替安装包验证。
- [ ] **全量与证据** 在同一提交执行 `python -m pytest tests/backend -q -rs`、`npm --prefix site/app test` 及 Task 2.6 的双皮肤与端到端命令。记录基线 SHA、构建 SHA、OS、Excel/Wind 版本、命令、退出码、跳过原因和脱敏证据。`scripts/verify_phase1_acceptance.py` 为编码前阶段一闸门，不能替代本节。P2-AC-01 至 07 按平台记录 `PASS/FAIL/未验证/后置`。当前仅按 macOS 适用项验收，真实 DM、官网、Mac Excel/Wind、人工验证和净机缺证据时如实标明。Windows 后置不阻塞 Mac 验收，双端最终收官仍须补齐 Windows 证据。
- [ ] **提交** `git add backend/bond_observatory_sidecar.spec backend/pyinstaller_hooks/hook-workflow.py tests/backend/test_phase2_bundle.py tests/backend/test_sidecar_lifecycle.py && git commit -m 'build: package acquisition providers and verify frozen sidecar lifecycle'`。仅提交配置和测试，排除工作库、凭证、浏览器目录、构建产物及原始登录日志。
