# Bond Observatory 二期第四轮修复施工单 · macOS

2026-12-16　｜　交给实施 Agent　｜　从第三轮实际工作区增量修订

**目标**　在 macOS 正式包中完成从 DM 确认发行人、选券、预估、首次采集，到 Wind 补缺、异常续传和看板对账的完整流程。修复历史单位、漏采和错误完成状态，保留一期 UI 与现有四步向导。

**执行依据**　[总纲 R3.1～R3.4、R5.1 和 §4](../specs/2026-12-06-local-cloud-architecture-design.md)决定业务口径，[UI 专项 §3～5](../specs/2026-12-13-bond-workbook-and-ui-design.md)决定控件与查阅行为，[二期计划 §0、§4](plan-phase2-data-ingestion.md)保留总体约束、七项验收与打包命令。[第三轮交付 §7](../specs/2026-12-15-phase2-remaining-delivery.md)是此前证据。本单列本轮差量，旧文档中已经实现的模块不得重复建设。历史交付记录里的旧单位、旧待决项和旧路径不能覆盖 12 月 16 日定案。

## 执行边界

- 工作目录 `/Users/jarvis/Documents/Github/bond-obsevatory`。基线 `main@eb8f8d0` 加现有未提交及未跟踪有效文件。先记录 `git status --short` 与相关文件指纹。不得重置、清理原工作区、仅从 HEAD 另起空白实现、提交或推送。
- 只做 macOS。Windows COM、Windows 安装与实机补测修复由负责人在 Mac 整体完成后统一处理，保留兼容接口。Apple 公证、第三期云端同步与管理员功能不在本轮。
- 禁止操作真实用户库、修改受保护黄金样本及其哈希、直接迁移旧库。迁移和故障注入只针对新建临时副本；若真实库需迁移，交付只读核对方案和回滚步骤，另等明确授权。不得将账号、会话、令牌、真实业务数据或本机临时库放进 Git、截图及报告。
- 默认离线。测试副本独占 `.tmp`、端口、构建目录、`BOND_OBS_DATA_DIR`，普通回归不得继承压力库。真实源仅在已有授权范围内用少量样本核对，用户本人完成授权及验证。无设备或权限时完成其余工作，标明未验及最小所需动作。
- 每个编号先核实当前源码，再写最小反例、观察失败、修复、重跑。已满足项用现有断言或可重复证据签出。不要用删除断言、扩大误差、将失败改成跳过或只验证内部辅助函数来通过。将失败原因和修复后结果按编号记录，只有真实待裁决问题才集中询问。

## 顺序与交付门槛

| 批次 | 优先级 | 交付门槛 | 对照 |
|---|---|---|---|
| A 金融口径与历史兼容 | P0 | 历史、新采、普通包与模板不混单位，换手率可复算 | AC-01～03、06 |
| B 采集与补缺完整性 | P0 | 不完整结果保持可重试，未查不冒充无成交 | AC-02、03、06 |
| C 执行、恢复与写后联动 | P0 | 单一执行者，切页可见，断点可恢复 | AC-04、05、07 |
| D 主体选券与执行预估 | P1 必交 | 发行人全称与流通中债券对应，名单和预估一致 | AC-01、07 |
| E 正式包与独立验收 | 必交 | 七项逐项列证，不以一期总检替代 | AC-01～07 |

先做 A。B 与 C 可按模块并行，但 `import_runner.py` 由一人合稿。D 先固定数据契约再联调。E 使用合稿后的同一源码快照，回归与打包串行。P1 同属本轮需求。

## A　金融口径与历史兼容

**落点**　`scripts/migrate_balance_units.py`、`scripts/build_golden_fixture.py`、`backend/app/db/bootstrap.py`、`backend/app/main.py`、`backend/app/services/{observatory_query,package_io}.py`、`backend/app/providers/{dm_provider,wind_base}.py`、`workflow/dm_source.py`。

- [ ] **A1 阻止首次迁移误放大。** 当前脚本按 `Wind`、`Wind Excel` 标签放大，新驱动正确写入的万元也使用 `Wind Excel`。库级标记只能防第二次运行。改为按可核验的版本、来源和记录身份识别旧值，模板、DM、已换算记录不再缩放；普通包能保留原标签，不能据标签判断单位。证据不足的行列为待核，不凭数值大小猜测，不计作可用精确分母。默认 dry-run 不写库，核对清单与实际执行使用同一判定，事务内复核，报告预计、实际、跳过、待核及前后差异。拒绝同一黄金文件的路径别名。
- [ ] **A2 打通冷启动和包流转。** 保留黄金原件与字节一致的复制契约。只对可确认来自冻结样本的全新运行副本，在首次业务读取前完成版本化单位处理；历史库和外来包不自动套用整库转换。对包导出、预检、导入和新库恢复传递单位信息，未知版本给出可见提示。普通包同键不覆盖。检查工作簿、看板、排序、行权余额、导出 CSV 及再次启动使用同一单位。旧黄金生成代码明确区分历史输入和以后生成的正确万元数据，不重建受保护资源。
- [ ] **A3 收益率与期限。** 保持逐笔 `volume/10` 面额万元和 `source_json.amount` 金额万元独立。两种收益率同时存在时按源精度判匹配，均不匹配时保留 RAW 和真实显示值，不能按距离强制选定，也不能在查询层回退为另一种收益率。缺明确期限时不计算该口径利差。保留交易所按渠道对账后取每日唯一记录的既定优先级。

**反例与验收**　新增 `tests/backend/test_balance_unit_compatibility.py`，扩展 `test_wind_drivers.py`、`test_dm_source_contract.py`、`test_exercise_balance_cross_market.py` 与 `test_package_io.py`。在同一副本构造同标签不同版本、未知来源、DM 近似、模板、包内携带历史标签六类记录。首次、第二次、故障回滚、导出回导都要验证。以 `149358.SZ` 的 `6.67661 亿元 → 66,766.1 万元` 和 `232480007.IB` 的 `300 亿元 → 3,000,000 万元` 作单位对照，发行规模不能代替任意日期余额。后者样例面额 8,160 万元对应换手率 `0.272%`，不能是 `2720%`。向实际查询接口断言该结果。另以 YTM=3%、YTE=1%、显示=1.8% 验 RAW。

```bash
python -m pytest -q tests/backend/test_balance_unit_compatibility.py tests/backend/test_wind_drivers.py tests/backend/test_dm_source_contract.py tests/backend/test_exercise_balance_cross_market.py tests/backend/test_package_io.py
```

## B　采集与补缺完整性

**落点**　`backend/app/providers/{wind_mac,wind_base,wind_provider,gap_planner,chinabond_provider}.py`、`backend/app/services/{import_runner,wind_template_importer,curve_sync}.py`、`site/app/src/components/{WindTemplateDrawer,CurveSyncActions}.jsx`。

- [ ] **B1 Wind 短响应。** `_fetch` 对短批次补 `None` 后又将其解释为已确认空白。为缺行保留明确未确认状态，只有稳定、完整返回的空白才参与无成交判断。逐批校验数量、日期和指标对应关系，读取通过稳定检查的快照。加载中、超时、错误、负值、部分缺失及价额矛盾都不得写成 OK 或 NO_TRADE。三项为零也不能仅凭归一化后全空推断无成交，需有明确来源依据。对已确认无成交只写三空，存量仍独立补齐。
- [ ] **B2 驱动降级。** 区分确实无驱动、无法授权、正控失败、读取超时与不完整数据。仅明确无驱动可按约定降级。Mac 实际采集前做可靠正控，异常样本不作唯一正控。仅补 Wind 而执行时驱动不可用，保留实际缺口和可理解的降级结果，不重采 DM，不报无意义空批次或虚假成功。可信发行规模才生成近似，缺值保持未知。只查询各自缺失日期，交易所券不请求银行间日量价。
- [ ] **B3 模板与驱动共用校验。** XLSX、CSV 同一套金额、面额、存量和 NO_TRADE 规则，`OK` 不再接受单个非负值。模板不允许新增未知券、覆盖已确认记录或用推算值冒充源值。限制展开体量、工作表和行列，流式提前终止。换文件、重验和关闭使原预览失效，过期 `>=900s` 拒绝并回收缓存。写事务内先核对券存在再提交。模板说明明确仅银行间量价限定 IB，存量可含交易所券。
- [ ] **B4 日历与增量。** 对每个市场逐日检查存续期内的日历覆盖。缺一段与全段缺失均返回可定位的市场、日期和处理提示，不以周一到周五猜测。已知休市可跳过。估值继续作增量主标尺，已有逐笔分页中断或部分导入证据时填充 `dm_review_dates`，仅有零成交不能推断缺采；覆盖未知要明确显示。
- [ ] **B5 中债曲线。** 保留官方 ID 解析、正控容差和 31 天切窗。按家族汇总全部窗口后校验每个应发布日与必要期限；空 `seriesData`、仅部分期限或前窗末尾缺日后窗恢复均不得推进完整覆盖。只允许整个请求末尾尚未发布的日期留空。增量起点按家族最早缺口或共同连续覆盖边界确定，不以全表最大日期跳过落后家族。超过 65 天的积压可分批处理。统一设置页提示与实际区间。

**反例与验收**　扩展 `tests/backend/test_wind_drivers.py`、`test_wind_template.py`、`test_providers_base_and_gap.py`、`test_import_runner.py`。21 天拆为 20+1，第一批只回 19 行，确保第 21 天不错位，前三项均缺行也不写 NO_TRADE。`232680045.IB / 2026-10-30` 价 100.122、金额 3,324,050,400 元、面额 0 保留待复核，禁止将反算的 332,000 万元写库。模板测试同一反例、预检后删券和重复提交。曲线测试 31+31+3、单家族落后、窗口边界缺日及末日未发布后复拉。已有实机参考为 11 家族、3,319 节点，动态验收按当次源响应对账。

```bash
python -m pytest -q tests/backend/test_wind_drivers.py tests/backend/test_wind_template.py tests/backend/test_providers_base_and_gap.py tests/backend/test_import_runner.py
```

## C　执行、恢复、设置与跨页联动

**落点**　`backend/sidecar_entry.py`、`backend/app/main.py`、`backend/app/routers/import_routes.py`、`backend/app/services/{import_engine,import_runner,error_text}.py`、`backend/app/providers/dm_provider.py`、`site/app/src/shell/{DesktopShell.jsx,useImportPlan.js}`、`site/app/src/pages/{ImportPage,SettingsPage,DatasetBrowserPage}.jsx`、`site/app/src/content/dashboard/DashboardContent.jsx`、`site/app/src/components/PackageTransferDrawer.jsx`。

- [ ] **C1 单一执行权。** 同一工作库先取得进程级独占执行权，再执行启动恢复。第二实例不能回收活跃任务。统一 start、resume、retry 和兼容 execute 的派工结果；处理 `ANOTHER_PLAN_RUNNING`、原线程退出与同方案再次启动的竞争。派工未被接受时，方案须可找到、可恢复且状态真实。DRAFT 可恢复及放弃，终态不可逆。前端核对 active 之前、失败或有开放方案时禁建，禁止用「开始新方案」清掉活跃状态。放弃前确认已提交与剩余数。
- [ ] **C2 不丢断点。** 统一暂停原因和在途项目回收，避免手动暂停遇到授权异常后遗留 RUNNING。单券异常继续后续券，持续断网或休眠等全局中断暂停，未提交券退回待办，已提交券不重复采集。授权失效需要本人处理时保存断点，自动呈现单一可见验证入口，验证成功后在导入页一键续跑。明确无业务权限单独报错，不反复尝试。保持逐券事务、领取与终态检查、空壳拦截和 SKIP 重算。
- [ ] **C3 设置状态。** 保存凭证只能显示「已保存，待验证」。提供保存并测试，只有当前账号的真实业务读取成功后才显示连接正常。清除需确认，取消无请求。切换账号、清除或取消后，旧验证结果不得恢复旧状态或覆盖新状态；窗口超时由后端回收。内部标识及敏感输入不进入前端结果、日志和异常文本。
- [ ] **C4 跨页更新。** 方案观察由壳层持有，按 ID 每秒轮询，手动刷新不叠加定时器。切页后保留执行进度、侧栏提示和返回在途方案的入口。按新增 DONE 项及实际 `changed_tables` 合并通知；每次成功写入都失效相关元数据、目录、看板、当前工作表和未关闭抽屉的范围，暂停、放弃与终态也处理已提交尾批。无变化、失败回滚和重复快照零额外业务查询。保持当前券、表、已应用区间、页码、分析篮与未应用草稿。
- [ ] **C5 复验一期边界。** 同一券同一表手动应用新日期时作废旧「全区间」成功和失败响应。公共日历与基准曲线按各自真实范围查询，覆盖日历外曲线，曲线登记无日期。普通包导入后立即在同一抽屉按筛选名单导出新增券。保持设置抽屉静置零重复请求。

**反例与验收**　两个实例争用同库、运行中放弃后立即新建、暂停撞上验证、5 券完成 2 券后强退重启只请求后 3 券、仅重试失败、切到工作簿观察 A 券入库而待选 B 不触发明细。模拟外部返回直至真实错误分类入口，不能只在最上层抛出预期异常。分别验证真实授权异常与无权限的用户提示。

```bash
python -m pytest -q tests/backend/test_import_engine.py tests/backend/test_import_runner.py tests/backend/test_dm_only_end_to_end.py tests/backend/test_api_security.py
(cd site/app && npx playwright test --config=playwright.config.mjs phase1-final-hardening phase1-export-scope phase2-import-wizard dataset-sidebar-count-refresh)
```

## D　主体选券与执行前预估

**落点**　`backend/app/providers/{dm_provider,gap_planner}.py`、`backend/app/services/selection_token.py`、`backend/app/routers/import_routes.py`、`site/app/src/adapters/localApiAdapter.js`、`site/app/src/pages/ImportPage.jsx`、`site/app/src/pages/import/import.css`。沿用现有四步、双主题、表格与按钮层级。

- [ ] **D1 主体身份。** 关键词仅联想候选。先选 DM 发行人全称，核对 `full_name` 和 `com_uni_code` 后，才读取该主体「流通中债券 → 债券明细」。扩展 `POST /api/import/search/bonds` 支持 `{issuer_full_name, com_uni_code}` 或 `{tokens}` 二选一。对照获授权数据源核实真实字段、总数、分页及市场。不得把关键词命中前 N 条当作发行人全集，不能靠期限过滤掩盖截断。源能力受限则明确显示未列全、统计范围和补录途径，此项保留部分完成。修改输入立即取消主体确认并废弃旧响应，不清掉已加入成员。
- [ ] **D2 名单与新券。** 支持完整代码和简称粘贴，带后缀只精确匹配。同一输入多候选单选或明确排除，未知项更正或排除，未处理不得前进。完整券码跨页、跨批、批内去重；相同数字不同市场分别保留。每券关联确认凭据，移出后清理无关凭据，避免重复提交首枚或合法大批次因字段容量失败。核实 200 个粘贴输入、跨主体分批及过期重确认。执行时比对确认的债券与发行人唯一编号，身份冲突零写入。补齐可信发行规模、起息日、到期日及条款来源，新券按真实存续期裁剪；缺失显示未知，不捏造近似余额。IB、SZ、SH、BJ 搜索与执行市场范围一致。
- [ ] **D3 筛选。** 先筛后分页。默认存续中、全市场、剩余期限严格 `>1年`、无上限、中债估值不限。只约束主体候选，显式粘贴不静默剔除短券。期限与估值支持独立单边/双边区间和清除重置，市场多选；补齐成交量、成交天数、节点日期、存续状态筛选及本地实际覆盖区间。展示简称、完整代码、市场、规模（亿元）、发行期限、原始复合剩余期限、行权/到期中债估值（%）和估值日。缺值单列，不按 0 筛；不逐券拉取完整历史来做选券。
- [ ] **D4 含权口径已定。** 首次与重置均默认下一有效行权期限 + YTE，切到期后使用最终到期期限 + YTM。普通券始终用到期口径。两套原始值同时保留，禁止交叉填补。截图中的成都成华国资经营投资有限责任公司用固定五行夹具验收：`13D+2.00Y` 两只、`120D+2.00Y` 两只、`3.75Y+5.00Y` 一只。仅默认期限时行权命中 1 只，到期命中 5 只。清除期限后设估值 1.50%～1.60%，`184185.SH` 的 1.5844% 入选、切到期 1.8975% 排除。精确 1 年不入选，清除后 SCP 与同业存单可见。
- [ ] **D5 预估。** `POST /api/import/estimate` 保留 `counts`、`plans`、三类缺口天数，增加 `estimated_rows`、`estimated_bytes`、`dm_seconds`、`wind_seconds`、`estimated_seconds`、`risk_level` 和估算依据。按本机同市场密度、分源窗口与吞吐估算，无依据显示区间或未知。显示确认总数、实际待采、四类计数、空间与行数、分项与总耗时、大批次预警；逐券列出代码、简称、通道、实际日期段、动作及估计时间。超 500 只或超 1,800 秒为 HIGH，未到 HIGH 且达到 250 只或 900 秒为 WARN。风险分级由后端统一返回。不得照搬线稿中的示例数字。
- [ ] **D6 确认。** 预估只读不联网，绑定名单、通道、日期和补缺设置。移出重算，移空返回第一步。提供近一年、近三年、存续全周期和自定义，非法日期不发预估。旧请求失效时释放其忙碌状态，迟到响应不覆盖新输入。全 SKIP 显示已完整、禁用执行。最终确认复列范围及风险，取消零写入；只允许当前有效快照启动一次。

**验收**　使用固定参数验证 200 只中 32 全新、108 增量、20 仅 Wind、40 跳过，实际待采 160 只。DM 18 分钟加 Wind 45 分钟应展示 63 分钟及 HIGH，移出后与新结果一致。新增真实 UI 场景，不能只调用内部函数断言。

```bash
python -m pytest -q tests/backend/test_dm_source_contract.py tests/backend/test_providers_base_and_gap.py tests/backend/test_dm_only_end_to_end.py
(cd site/app && npx playwright test --config=playwright.config.mjs phase2-import-wizard)
```

## E　验收与交付

- [ ] 在仓库根激活虚拟环境。先完成 A～D 定向回归，后按[二期计划 §4.1](plan-phase2-data-ingestion.md#41-打包与收官施工清单)重建 Sidecar、本地及云端包、macOS 应用和签名后 DMG。检查 `NSAppleEventsUsageDescription`、DMG 内外二进制一致性与签名完整性。使用本轮签名后的 `.app` 做三次启停。正式包禁用测试假源，E2E 明确标记离线。

```bash
source .venv/bin/activate
unset BOND_OBS_STRESS_DB BOND_OBS_E2E_STRESS_DB BOND_OBS_OFFLINE_SOURCE
python scripts/build_golden_fixture.py --verify-only
npm --prefix site/app test
python scripts/verify_phase1_acceptance.py --app 'src-tauri/target/release/bundle/macos/Bond Observatory.app'
```

- [ ] 五万券测试在副本独占执行。保留全库对照，另在 `tests/e2e/phase1-stress.spec.mjs` 实际筛选 IB，提交完整非空 `filtered_codes`，校验 SQL、请求及下载文件券码集合一致，不以 `bond_codes:null` 的全库文件替代。平台和外部源实测与离线回归分栏。
- [ ] 单独交付二期验收表，每行记录实施版本、场景、实际与预期、日志或截图、结论。结论用通过、失败、未验证、后置。下表是最低证据要求。

| 计划编号 | 本轮最低证据 |
|---|---|
| AC-01 | 正式应用从空业务库（保留公共表）确认发行人、跨批粘贴、预估移券、DM 新券首采、重跑零增量、工作簿及看板对账 |
| AC-02 | Mac 实机量价与余额原值、单位、落库及换手率；短响应、异常日不记完成。Windows 后置 |
| AC-03 | DM_ONLY → 近似 → Wind 部分补齐 → 全部精确 → 重跑零重复请求，另附中债跨窗口同步证据 |
| AC-04 | 人工验证与全局中断两条路径各自保留前两券，恢复仅跑后三券，明确真实环境与可控模拟的区别 |
| AC-05 | 并发创建、双实例、暂停恢复、派工拒绝、放弃后立即新建，前端禁建且后端冲突不丢执行权 |
| AC-06 | Excel/CSV 混入未知券整包零写入，合法补缺、重复跳过、近似升级与过期预检 |
| AC-07 | 双主题的主体候选、预估风险、进度与恢复、设置、模板及跨页刷新，发布包隔离检查 |

- [ ] 交付修订清单编号对应的修改及证据索引、测试命令与退出码、包路径及 SHA-256、必要的实机复核步骤。未验证场景如实保留；不将一期总检 PASS 当作二期完成。向负责人汇报时只提出仍需裁决的问题，已定事项留在验收记录中。
